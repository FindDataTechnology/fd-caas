#!/usr/bin/env python3
"""故事探针：add-video-metrics-visual 的 3 条场景（趋势序列 + 平台维度对比 + 控制台折线图容器）。

  acc-cvl-metrics-visual-1  空库：metrics_trend 的 series.weeks 补齐且 platforms=[]；
                            series 与 weeks 窗口一致；只读不写表
  acc-cvl-metrics-visual-2  有样本（两平台两周）：series.platforms 的 points/latest/previous/
                            delta/基线/状态/告警周/告警数/最佳最差周与 weeks 分解一致；
                            单周时 delta=None
  acc-cvl-metrics-visual-3  控制台：首页含平台互动率折线图 / 每周告警数 / 平台维度对比表
                            与 Canvas 函数且零外链；GET /api/content/trend 返回 series 且与模块口径一致；
                            读请求前后各表行数不变

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_metrics_visual.py <scenario-id | all>
"""

import http.client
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-visual-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import console_server, metrics  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = (
    "acc-cvl-metrics-visual-1",
    "acc-cvl-metrics-visual-2",
    "acc-cvl-metrics-visual-3",
)
TOKEN = "probe-visual-token"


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


def _snap(db, iid, platform, ts, views, likes):
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          (iid, platform, ts, "manual:test", _ok_payload(views, likes, 20, 30, 10)))


def _seed_two_platforms(db):
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}),
               "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    for platform in ("xiaohongshu", "douyin"):
        for iid in ("p1", "p2", "p3"):
            _snap(db, iid, platform, "2026-11-16T08:00:00+08:00", 1000, 100)
        for iid in ("p1", "p2"):
            _snap(db, iid, platform, "2026-12-08T10:00:00+08:00", 1000, 100)
    # 当前周：xhs 点赞 50 → 互动 0.11（3 条 alert）；douyin 保持 0.16（健康）
    _snap(db, "p3", "xiaohongshu", "2026-12-15T10:00:00+08:00", 1000, 50)
    _snap(db, "p3", "douyin", "2026-12-15T10:00:00+08:00", 1000, 100)


def _http(port, method, path, payload=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {}
    body = None
    if payload is not None:
        body = json.dumps(payload)
        headers["Content-Type"] = "application/json"
    if method == "POST":
        headers["X-VAAS-Console-Token"] = TOKEN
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
    out = tools.metrics_trend(weeks=2, anchor="2026-12-30")
    check(out["ok"] is True, f"空库应 ok：{_short(out)}")
    series = out["series"]
    check(series["weeks"] == [
        {"week_start": "2026-12-21", "week_end": "2026-12-27", "is_anchor_week": False,
         "alerts_count": 0},
        {"week_start": "2026-12-28", "week_end": "2027-01-03", "is_anchor_week": True,
         "alerts_count": 0},
    ], f"空库 series.weeks 不对：{_short(series['weeks'])}")
    check(series["platforms"] == [], f"空库 series.platforms 应为空：{_short(series['platforms'])}")
    check(series["weeks"] == [
        {"week_start": w["week_start"], "week_end": w["week_end"],
         "is_anchor_week": w["is_anchor_week"], "alerts_count": w["alerts_count"]}
        for w in out["weeks"]
    ], "series.weeks 应与 weeks 对齐")
    check(_table_counts(env["db"]) == before, "metrics_trend 不得写表")


def probe_2(tmp):
    env = _fresh(tmp)
    _seed_two_platforms(env["db"])
    before = _table_counts(env["db"])
    out = tools.metrics_trend(weeks=2, anchor="2026-12-16")
    check(out["ok"] is True, f"有样本应 ok：{_short(out)}")
    series = out["series"]
    check(series["weeks"] == [
        {"week_start": "2026-12-07", "week_end": "2026-12-13", "is_anchor_week": False,
         "alerts_count": 0},
        {"week_start": "2026-12-14", "week_end": "2026-12-20", "is_anchor_week": True,
         "alerts_count": 3},
    ], f"series.weeks 不对：{_short(series['weeks'])}")
    plats = {p["platform"]: p for p in series["platforms"]}
    check(list(plats) == ["douyin", "xiaohongshu"], f"平台对比顺序不对：{list(plats)}")
    xhs = plats["xiaohongshu"]
    check([pt["week_start"] for pt in xhs["points"]] == ["2026-12-07", "2026-12-14"],
          f"points 周序不对：{_short(xhs['points'])}")
    check(xhs["latest"] == 0.11 and xhs["previous"] == 0.16 and xhs["delta"] == -0.05,
          f"最新/上周/环比不对：{_short(xhs)}")
    check(xhs["baseline_median"] == 0.16 and xhs["baseline_days"] == 28,
          f"基线不对：{_short(xhs)}")
    check(xhs["state"] == "alert" and xhs["alert_weeks"] == 1 and xhs["alerts_total"] == 3,
          f"告警周统计不对：{_short(xhs)}")
    check(xhs["best"] == {"week_start": "2026-12-07", "value": 0.16}
          and xhs["worst"] == {"week_start": "2026-12-14", "value": 0.11},
          f"最佳/最差周不对：{_short(xhs)}")
    pts = {pt["week_start"]: pt for pt in xhs["points"]}
    prev_pt, cur_pt = pts["2026-12-07"], pts["2026-12-14"]
    check(prev_pt["state"] == "no_baseline" and prev_pt["baseline_days"] == 21
          and prev_pt["alerts_count"] == 0, f"上周 point 不对：{_short(prev_pt)}")
    check(cur_pt["state"] == "alert" and cur_pt["baseline_days"] == 28
          and cur_pt["baseline_median"] == 0.16 and cur_pt["engagement_rate_median"] == 0.11
          and cur_pt["alerts_count"] == 3, f"本周 point 不对：{_short(cur_pt)}")
    # 与 weeks 周分解口径交叉一致
    for i, w in enumerate(out["weeks"]):
        for platform in ("xiaohongshu", "douyin"):
            p = plats[platform]["points"][i]
            src = w["platforms"].get(platform)
            check(src is not None and p["state"] == src["state"]
                  and p["baseline_days"] == src["baseline_days"]
                  and p["engagement_rate_median"] == src["engagement_rate_median"],
                  f"series 与 weeks 不一致：{platform} {p['week_start']}")
            n_scope = sum(1 for a in w["alerts"] if a.get("scope") == f"platform:{platform}")
            check(p["alerts_count"] == n_scope, f"平台告警数不对：{platform} {p['week_start']}")

    douyin = plats["douyin"]
    check(douyin["latest"] == 0.16 and douyin["delta"] == 0.0
          and douyin["state"] == "healthy" and douyin["alert_weeks"] == 0
          and douyin["alerts_total"] == 0, f"douyin 摘要不对：{_short(douyin)}")
    check(len(douyin["points"]) == 2 and all(
        {"week_start", "week_end", "engagement_rate_median", "baseline_days", "state", "alerts_count"}
        <= set(pt) for pt in douyin["points"]), "douyin points 形状不对")

    one = tools.metrics_trend(weeks=1, anchor="2026-12-16")
    one_xhs = next(p for p in one["series"]["platforms"] if p["platform"] == "xiaohongshu")
    check([pt["week_start"] for pt in one_xhs["points"]] == ["2026-12-14"],
          f"单周 points 不对：{_short(one_xhs['points'])}")
    check(one_xhs["latest"] == 0.11 and one_xhs["previous"] is None
          and one_xhs["delta"] is None, f"单周 delta 应为 None：{_short(one_xhs)}")
    check(one_xhs["best"] == {"week_start": "2026-12-14", "value": 0.11}
          and one_xhs["worst"] == {"week_start": "2026-12-14", "value": 0.11},
          f"单周最佳/最差应同周：{_short(one_xhs)}")
    check(out == tools.metrics_trend(weeks=2, anchor="2026-12-16"), "重复调用应确定性一致")
    check(_table_counts(env["db"]) == before, "metrics_trend 不得写表")


def probe_3(tmp):
    env = _fresh(tmp)
    _seed_two_platforms(env["db"])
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
        for needle in ("平台互动率折线图", "每周需关注告警数", "平台维度对比",
                       "trend-chart-rate", "trend-chart-alerts", "trend-platform-table",
                       "trend-platform-rows", "drawRateChart", "drawAlertsChart",
                       "renderTrendPlatforms", 'getContext("2d")'):
            check(needle in html, f"页面缺元素：{needle}")
        check("http://" not in html and "https://" not in html, "控制台模板不得有外链")
        status, data = _http(port, "GET", "/api/content/trend?weeks=2&anchor=2026-12-16")
        check(status == 200, f"trend 接口应 200：{status}")
        mod = metrics.build_trend(weeks=2, anchor="2026-12-16")
        check(data == mod, "接口与模块口径不一致")
        series = data["series"]
        check([p["platform"] for p in series["platforms"]] == ["douyin", "xiaohongshu"],
              f"接口平台对比不对：{_short(series['platforms'])}")
        xhs = next(p for p in series["platforms"] if p["platform"] == "xiaohongshu")
        check(xhs["latest"] == 0.11 and xhs["delta"] == -0.05 and xhs["alerts_total"] == 3,
              f"接口最新周摘要不对：{_short(xhs)}")
        status, one = _http(port, "GET", "/api/content/trend?weeks=1&anchor=2026-12-16")
        check(status == 200, f"单周 trend 应 200：{status}")
        one_xhs = next(p for p in one["series"]["platforms"] if p["platform"] == "xiaohongshu")
        check(one_xhs["delta"] is None and len(one_xhs["points"]) == 1,
              f"接口单周 delta 应为 None：{_short(one_xhs)}")
        status, err = _http(port, "GET", "/api/content/trend?anchor=bad-day")
        check(status == 400 and err == {"error": "invalid_day"}, f"非法 anchor 应 400：{status} {err}")
        status, err = _http(port, "POST", "/api/content/trend", {})
        check(status == 405 and err == {"error": "method_not_allowed"}, f"POST 应 405：{status} {err}")
        check(_table_counts(env["db"]) == before, "控制台 trend 读面不得写表")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


_PROBES = {
    "acc-cvl-metrics-visual-1": probe_1,
    "acc-cvl-metrics-visual-2": probe_2,
    "acc-cvl-metrics-visual-3": probe_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_metrics_visual.py <acc-cvl-metrics-visual-* | all>", file=sys.stderr)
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
    with tempfile.TemporaryDirectory(prefix="probe-visual-") as tmp:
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