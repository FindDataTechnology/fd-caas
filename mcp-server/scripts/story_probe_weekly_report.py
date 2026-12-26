#!/usr/bin/env python3
"""故事探针：add-video-weekly-report 的 3 条场景（周报生成幂等 + 内容与 Markdown + 控制台周报面）。

  acc-cvl-weekly-report-1  CLI/main：生成落库 weekly_reports +1、其他表不变；同一自然周再跑
                           not_due=true（already_generated，不增行）；--force 追加一期；列表读面
                           新→旧且 latest 最新；非法 anchor/weeks/limit 报错
  acc-cvl-weekly-report-2  内容与 Markdown：两周样本 → verdict expanding、platform 对比
                           latest 0.11/previous 0.16/delta -0.05、best/worst、告警 3 条；
                           metrics_weekly_report 只读且与 build_weekly_report 一致；非法参数返回错误
  acc-cvl-weekly-report-3  控制台：首页含「周报」「生成周报」等容器且零外链；GET 读面初始空 /
                           limit 非法 400；POST 无令牌 403、非法 body/参数 400；带令牌生成 →
                           200 + trigger=console；同周再 POST not_due=true 不增行；force 增行；
                           GET 读面只读；POST 读路由 / GET 写路由均 405

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_weekly_report.py <scenario-id | all>
"""

import contextlib
import http.client
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-report-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import console_server, weekly_report  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = (
    "acc-cvl-weekly-report-1",
    "acc-cvl-weekly-report-2",
    "acc-cvl-weekly-report-3",
)
TOKEN = "probe-report-token"


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=700):
    return json.dumps(obj, ensure_ascii=False, default=str)[:n]


def _fresh(tmp):
    tmp = Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    os.environ["VAAS_COOKIE_DIR"] = str(tmp / "cookies")
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    return {"tmp": tmp, "db": db}


def _exec(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _table_counts(db):
    conn = sqlite3.connect(str(db))
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {n: conn.execute(f"SELECT COUNT(*) FROM {n}").fetchone()[0] for n in names}
    finally:
        conn.close()


def _ok_payload(views, likes, comments=0, collects=0, shares=0):
    return json.dumps({"status": "ok", "metrics": {
        "views": views, "likes": likes, "comments": comments,
        "collects": collects, "shares": shares}})


def _snap(db, iid, ts, views, likes):
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          (iid, "xiaohongshu", ts, "manual:test", _ok_payload(views, likes, 20, 30, 10)))


def _seed_alert_week(db):
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}),
               "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    for iid in ("p1", "p2", "p3"):
        _snap(db, iid, "2026-11-16T08:00:00+08:00", 1000, 100)
    for iid in ("p1", "p2"):
        _snap(db, iid, "2026-12-08T10:00:00+08:00", 1000, 100)
    _snap(db, "p3", "2026-12-15T10:00:00+08:00", 1000, 50)


def _cli(db, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = weekly_report.main(["--db", str(db)] + list(argv))
    raw = buf.getvalue().strip()
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise ProbeFail(f"CLI 输出不是 JSON：{raw[:200]} ({exc})")
    return rc, payload


def _http(port, method, path, payload=None, token=TOKEN, raw=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {}
    body = None
    if raw is not None:
        body = raw
        headers["Content-Type"] = "application/json"
    elif payload is not None:
        body = json.dumps(payload)
        headers["Content-Type"] = "application/json"
    if method == "POST" and token is not None:
        headers["X-VAAS-Console-Token"] = token
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    data = resp.read()
    status = resp.status
    ctype = resp.getheader("Content-Type") or ""
    conn.close()
    if "application/json" in ctype:
        return status, json.loads(data or b"{}")
    return status, data.decode("utf-8", errors="replace")


def probe_1(tmp):
    env = _fresh(tmp)
    before = _table_counts(env["db"])
    rc, out = _cli(env["db"], ["--anchor", "2026-12-23", "--weeks", "2"])
    check(rc == 0 and out.get("ok") is True and out.get("not_due") is False,
          f"首次生成应 ok/not_due=false：rc={rc} {_short(out)}")
    rep = out["report"]
    check(rep["trigger"] == "cli" and rep["anchor"] == "2026-12-23"
          and rep["week_start"] == "2026-12-21" and rep["week_end"] == "2026-12-27"
          and rep["weeks"] == 2, f"周报元信息不对：{_short(rep)}")
    check(rep["summary"]["weeks_requested"] == 2 and rep["summary"]["week_start"] == "2026-12-21",
          f"summary 不一致：{_short(rep['summary'])}")
    check("# 视频内容飞轮周报（2026-12-21 ~ 2026-12-27）" in rep["markdown"], "Markdown 标题不对")
    after = _table_counts(env["db"])
    check(after["weekly_reports"] == before["weekly_reports"] + 1,
          f"应新增 1 期周报：{before['weekly_reports']} -> {after['weekly_reports']}")
    for name, n in before.items():
        if name != "weekly_reports":
            check(after[name] == n, f"生成周报不应改表 {name}")

    rc, out2 = _cli(env["db"], ["--anchor", "2026-12-25", "--weeks", "2"])
    check(rc == 0 and out2.get("ok") is True and out2.get("not_due") is True
          and out2.get("reason") == "already_generated", f"同周再跑应幂等：{_short(out2)}")
    check(out2["report"]["id"] == rep["id"] and out2["report"]["trigger"] == "cli",
          f"幂等应返回原周报：{_short(out2['report'])}")
    check(_table_counts(env["db"])["weekly_reports"] == after["weekly_reports"],
          "幂等不得新增行")

    rc, out3 = _cli(env["db"], ["--anchor", "2026-12-25", "--weeks", "2", "--force"])
    check(rc == 0 and out3.get("ok") is True and out3.get("not_due") is False
          and out3["report"]["id"] > rep["id"], f"--force 应追加新一期：{_short(out3)}")
    check(_table_counts(env["db"])["weekly_reports"] == after["weekly_reports"] + 1,
          "--force 应新增 1 行")

    hist = weekly_report.list_weekly_reports(limit=5,)
    check(hist["ok"] is True and hist["total"] == 2 and hist["count"] == 2
          and hist["latest"]["id"] == out3["report"]["id"]
          and [r["id"] for r in hist["reports"]] == [out3["report"]["id"], rep["id"]],
          f"列表读面不对：{_short(hist)}")

    rc, bad = _cli(env["db"], ["--anchor", "bad"])
    check(rc == 1 and bad == {"ok": False, "error": "invalid_day"},
          f"非法 anchor 应 rc=1/invalid_day：rc={rc} {_short(bad)}")
    rc, bad = _cli(env["db"], ["--weeks", "0"])
    check(rc == 1 and bad == {"ok": False, "error": "invalid_weeks"},
          f"非法 weeks 应 rc=1/invalid_weeks：rc={rc} {_short(bad)}")
    for lim in (0, 101, True, "5"):
        try:
            weekly_report.list_weekly_reports(limit=lim)
        except ValueError as exc:
            check(str(exc) == "invalid_limit", f"非法 limit 错误码不对：{exc}")
        else:
            raise ProbeFail(f"非法 limit={lim!r} 应抛 invalid_limit")


def probe_2(tmp):
    env = _fresh(tmp)
    _seed_alert_week(env["db"])
    before = _table_counts(env["db"])
    report = weekly_report.build_weekly_report(anchor="2026-12-16", weeks=2)
    check(report["version"] == 1 and report["anchor"] == "2026-12-16"
          and report["week_start"] == "2026-12-14" and report["week_end"] == "2026-12-20",
          f"基础字段不对：{_short(report)}")
    check(report["verdict"] == "expanding", f"verdict 应为 expanding：{report['verdict']}")
    trend = report["counts"]["trend"]
    check(trend["latest_alerts"] == 3 and trend["previous_alerts"] == 0
          and trend["alerts_delta"] == 3, f"告警统计不对：{_short(trend)}")
    check(report["output"]["slots_ok"] == 4 and report["output"]["slots_total"] == 9,
          f"产出槽不对：{_short(report['output'])}")
    check(len(report["platforms"]) == 1, f"平台对比应 1 行：{_short(report['platforms'])}")
    p = report["platforms"][0]
    check(p["platform"] == "xiaohongshu" and p["latest"] == 0.11
          and p["previous"] == 0.16 and p["delta"] == -0.05
          and p["baseline_median"] == 0.16 and p["baseline_days"] == 28
          and p["state"] == "alert" and p["alert_weeks"] == 1 and p["alerts_total"] == 3,
          f"平台对比行不对：{_short(p)}")
    check(p["best"] == {"week_start": "2026-12-07", "value": 0.16}
          and p["worst"] == {"week_start": "2026-12-14", "value": 0.11},
          f"最佳/最差周不对：{_short(p)}")
    check([a["metric"] for a in report["attention"]] == ["likes", "engagement_rate", "like_rate"],
          f"需关注告警不对：{_short(report['attention'])}")
    check(any("xiaohongshu 跌破基线的 3 条告警" in a for a in report["actions"]),
          f"建议动作缺平台告警项：{_short(report['actions'])}")
    check(any("告警较上周增加 3 条" in a for a in report["actions"]),
          f"建议动作缺新增告警项：{_short(report['actions'])}")
    check(any("产出槽无数据 5 个" in r for r in report["risks"]),
          f"风险缺产出槽项：{_short(report['risks'])}")
    md = report["markdown"]
    for needle in (
        "# 视频内容飞轮周报（2026-12-14 ~ 2026-12-20）",
        "## 本周结论", "## 亮点", "## 需关注告警（3 条）", "## 平台维度对比", "## 建议动作",
        "xiaohongshu 互动 11.0%（需关注，基线 16.0%（28 天））",
        "| xiaohongshu | 11.0% | 16.0% | -5.0 pp | 16.0%（28 天） | 需关注 | 1 周 / 3 条 |",
        "- 效果：xiaohongshu 互动 11.0%（需关注，基线 16.0%（28 天））",
        "1. 优先复盘 xiaohongshu 跌破基线的 3 条告警",
    ):
        check(needle in md, f"Markdown 缺内容：{needle}")
    check(_table_counts(env["db"]) == before, "build_weekly_report 与工具不得写表")

    out = tools.metrics_weekly_report(anchor="2026-12-16", weeks=2)
    check(out.get("ok") is True and {k: v for k, v in out.items() if k != "ok"} == report,
          "metrics_weekly_report 应与 build_weekly_report 一致")
    for bad in (0, 13, True, "4"):
        check(tools.metrics_weekly_report(anchor="2026-12-16", weeks=bad)
              == {"ok": False, "error": "invalid_weeks"}, f"非法 weeks={bad!r} 应报 invalid_weeks")
    check(tools.metrics_weekly_report(anchor="bad") == {"ok": False, "error": "invalid_day"},
          "非法 anchor 应报 invalid_day")
    check(_table_counts(env["db"]) == before, "工具只读不得写表")


def probe_3(tmp):
    env = _fresh(tmp)
    downloads = env["tmp"] / "downloads"
    downloads.mkdir(exist_ok=True)
    before = _table_counts(env["db"])
    srv = console_server.create_console_server(
        db_path=env["db"], downloads_root=downloads, port=0, token=TOKEN
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        status, html = _http(port, "GET", "/")
        check(status == 200, f"首页应 200：{status}")
        for needle in ("周报", "生成周报", "report-generate", "report-latest", "report-history",
                       "/api/content/reports", "/api/content/reports/generate",
                       "renderReports", "loadReports"):
            check(needle in html, f"页面缺元素：{needle}")
        check("http://" not in html and "https://" not in html, "控制台模板不得有外链")

        status, data = _http(port, "GET", "/api/content/reports")
        check(status == 200 and data == {
            "ok": True, "version": 1, "total": 0, "count": 0,
            "latest": None, "reports": [],
        }, f"初始周报读面应为空：{status} {_short(data)}")
        for bad in ("0", "101", "abc", "5.5"):
            status, err = _http(port, "GET", "/api/content/reports?limit=" + bad)
            check(status == 400 and err == {"error": "invalid_limit"},
                  f"非法 limit={bad} 应 400：{status} {err}")

        status, err = _http(port, "POST", "/api/content/reports/generate",
                            {"anchor": "2026-12-30"}, token=None)
        check(status == 403 and err == {"error": "forbidden"}, f"无令牌应 403：{status} {err}")
        status, err = _http(port, "POST", "/api/content/reports/generate", {"anchor": "bad"})
        check(status == 400 and err == {"error": "invalid_day"}, f"非法 anchor 应 400：{status} {err}")
        status, err = _http(port, "POST", "/api/content/reports/generate",
                            {"anchor": "2026-12-30", "weeks": 0})
        check(status == 400 and err == {"error": "invalid_weeks"}, f"非法 weeks 应 400：{status} {err}")
        for body in ({"anchor": "2026-12-30", "weeks": "4"},
                     {"anchor": "2026-12-30", "weeks": True},
                     {"anchor": "2026-12-30", "force": "yes"}):
            status, err = _http(port, "POST", "/api/content/reports/generate", body)
            check(status == 400 and err == {"error": "invalid_body"},
                  f"非法 body={body} 应 400：{status} {err}")
        status, err = _http(port, "POST", "/api/content/reports/generate", raw=b"not-json")
        check(status == 400 and err == {"error": "invalid_body"}, f"非 JSON 应 400：{status} {err}")

        status, data = _http(port, "POST", "/api/content/reports/generate", {"anchor": "2026-12-30"})
        check(status == 200 and data.get("ok") is True and data.get("not_due") is False,
              f"生成周报应 200/ok：{status} {_short(data)}")
        rep = data["report"]
        check(rep["trigger"] == "console" and rep["week_start"] == "2026-12-28"
              and rep["week_end"] == "2027-01-03"
              and "# 视频内容飞轮周报（2026-12-28 ~ 2027-01-03）" in rep["markdown"],
              f"控制台周报内容不对：{_short(rep)}")
        after_post = _table_counts(env["db"])
        check(after_post["weekly_reports"] == 1
              and all(after_post[k] == v for k, v in before.items() if k != "weekly_reports"),
              f"生成周报落库异常：{_short(after_post)}")

        status, hist = _http(port, "GET", "/api/content/reports?limit=5")
        check(status == 200 and hist["total"] == 1 and hist["count"] == 1
              and hist["latest"]["id"] == rep["id"]
              and hist["reports"][0]["markdown"] == rep["markdown"],
              f"GET 周报读面不对：{status} {_short(hist)}")
        status, data2 = _http(port, "POST", "/api/content/reports/generate",
                              {"anchor": "2026-12-31"})
        check(status == 200 and data2.get("ok") is True and data2.get("not_due") is True
              and data2.get("reason") == "already_generated"
              and data2["report"]["id"] == rep["id"],
              f"同周应幂等：{status} {_short(data2)}")
        check(_table_counts(env["db"])["weekly_reports"] == 1, "幂等不得增行")
        status, data3 = _http(port, "POST", "/api/content/reports/generate",
                              {"anchor": "2026-12-31", "force": True})
        check(status == 200 and data3.get("ok") is True and data3.get("not_due") is False
              and data3["report"]["id"] > rep["id"], f"force 应追加：{status} {_short(data3)}")
        status, hist2 = _http(port, "GET", "/api/content/reports")
        check(status == 200 and hist2["total"] == 2 and hist2["latest"]["id"] == data3["report"]["id"],
              f"force 后历史不对：{_short(hist2)}")

        read_before = _table_counts(env["db"])
        status, _ = _http(port, "GET", "/api/content/reports?limit=10")
        check(status == 200 and _table_counts(env["db"]) == read_before,
              "GET /api/content/reports 必须只读")
        status, err = _http(port, "POST", "/api/content/reports", {})
        check(status == 405 and err == {"error": "method_not_allowed"},
              f"POST 读路由应 405：{status} {err}")
        status, err = _http(port, "GET", "/api/content/reports/generate")
        check(status == 405 and err == {"error": "method_not_allowed"},
              f"GET 写路由应 405：{status} {err}")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


_PROBES = {
    "acc-cvl-weekly-report-1": probe_1,
    "acc-cvl-weekly-report-2": probe_2,
    "acc-cvl-weekly-report-3": probe_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_weekly_report.py <acc-cvl-weekly-report-* | all>", file=sys.stderr)
        return 2
    arg = argv[1]
    if arg == "all":
        targets = list(SCENARIOS)
    elif arg in SCENARIOS:
        targets = [arg]
    else:
        print(f"未知场景: {arg}", file=sys.stderr)
        return 2
    failed = 0
    with tempfile.TemporaryDirectory(prefix="probe-report-") as tmp:
        for sid in targets:
            try:
                _PROBES[sid](Path(tmp) / sid)
                print(f"PROBE OK {sid}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"PROBE FAIL {sid}: {type(exc).__name__}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
