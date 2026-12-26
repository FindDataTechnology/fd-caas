#!/usr/bin/env python3
"""故事探针：add-video-metrics-trend 的 3 条场景（多周趋势 + 告警变化 + 控制台周读面）。

  acc-cvl-metrics-trend-1  空库：metrics_trend 返回指定周数且时间升序、每周 24 指标全 no_value、0 告警；
                           非法 weeks → invalid_weeks，非法 anchor → invalid_day；只读不写表
  acc-cvl-metrics-trend-2  有样本：跨两周趋势，上一周无告警（基线不足 → no_baseline），当前周基线满 28 天
                           后点赞数/互动率/点赞率 3 条 alert，alerts_delta=3；重复调用结果一致
  acc-cvl-metrics-trend-3  控制台：GET /api/content/trend?weeks=&anchor= 与模块口径一致，
                           非法参数 400、POST 405；首页含「多周指标趋势」「切换周次」「/api/content/trend」；
                           HTTP 读请求前后各表行数不变

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_metrics_trend.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-trend-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import console_server, metrics  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = (
    "acc-cvl-metrics-trend-1",
    "acc-cvl-metrics-trend-2",
    "acc-cvl-metrics-trend-3",
)
TOKEN = "probe-trend-token"
KPI_KEYS = [k for k, _, _, _ in metrics.KPI_SLOTS]


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=600):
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


def _seed_two_weeks(db):
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}),
               "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    # 基线起点 11-16：三平台同 0.16，使 12-14 周基线天数 = 28
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "xiaohongshu", "2026-11-16T08:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    # 上一周（12-07）：p1/p2 快照，互动率 0.16，无告警（基线天数 21 < 28 → no_baseline）
    for iid in ("p1", "p2"):
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "xiaohongshu", "2026-12-08T10:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    # 当前周（12-14）：p3 点赞 50 → 互动率 0.11 < 0.112，3 条 alert
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "xiaohongshu", "2026-12-15T10:00:00+08:00", "manual:test", _ok_payload(1000, 50, 20, 30, 10)))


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
    check(out["counts"]["weeks"] == 2 and len(out["weeks"]) == 2, "应返回 2 周")
    check([w["week_start"] for w in out["weeks"]] == ["2026-12-21", "2026-12-28"],
          f"周窗口顺序不对：{[w['week_start'] for w in out['weeks']]}")
    check([w["is_anchor_week"] for w in out["weeks"]] == [False, True], "当前周标记不对")
    for w in out["weeks"]:
        check(w["alerts"] == [] and w["alerts_count"] == 0, "空库不应告警")
        check(w["platforms"] == {}, "空库不应有平台")
        check(w["by_state"] == {"no_value": 24}, f"空库应 24 项 no_value：{_short(w['by_state'])}")
        check(set(w["output"]["slots"]) == set(KPI_KEYS) and w["output"]["slots_ok"] == 0,
              "空库产出槽应为空")
    check(out["platforms"] == [], "空库平台列表应为空")
    check(out["counts"]["alerts_total"] == 0 and out["counts"]["alerts_delta"] == 0,
          f"空库告警统计不对：{_short(out['counts'])}")
    for bad in (0, 13, True, "4"):
        check(tools.metrics_trend(weeks=bad) == {"ok": False, "error": "invalid_weeks"},
              f"非法 weeks={bad!r} 应报 invalid_weeks")
    check(tools.metrics_trend(anchor="bad") == {"ok": False, "error": "invalid_day"},
          "非法 anchor 应报 invalid_day")
    check(tools.metrics_trend(weeks=2, anchor="2026-12-30") == out, "同一数据重复调用应一致")
    check(_table_counts(env["db"]) == before, "metrics_trend 不得写表")


def probe_2(tmp):
    env = _fresh(tmp)
    _seed_two_weeks(env["db"])
    before = _table_counts(env["db"])
    out = tools.metrics_trend(weeks=2, anchor="2026-12-16")
    check(out["ok"] is True, f"有样本应 ok：{_short(out)}")
    check([w["week_start"] for w in out["weeks"]] == ["2026-12-07", "2026-12-14"],
          "两周窗口不对")
    prev, latest = out["weeks"]
    check(prev["alerts_count"] == 0 and prev["alerts"] == [], f"上一周不应告警：{_short(prev)}")
    prev_xhs = prev["platforms"]["xiaohongshu"]
    check(prev_xhs["state"] == "no_baseline" and prev_xhs["baseline_days"] == 21,
          f"上一周应 no_baseline / 21 天：{_short(prev_xhs)}")
    check(latest["alerts_count"] == 3, f"当前周应有 3 条告警：{_short(latest['alerts'])}")
    check([a["metric"] for a in latest["alerts"]] == ["likes", "engagement_rate", "like_rate"],
          f"告警指标顺序不对：{_short(latest['alerts'])}")
    check(latest["alerts"][1]["display"] == "11.0%" and latest["alerts"][1]["band"] == [0.112, 0.208],
          f"互动率告警展示不对：{_short(latest['alerts'][1])}")
    xhs = latest["platforms"]["xiaohongshu"]
    check(xhs["state"] == "alert" and xhs["baseline_days"] == 28
          and xhs["baseline_median"] == 0.16 and xhs["views_median"] == 1000,
          f"当前周平台摘要不对：{_short(xhs)}")
    check(out["platforms"] == ["xiaohongshu"], f"平台列表不对：{out['platforms']}")
    check(out["counts"] == {
        "weeks": 2, "weeks_with_alerts": 1, "alerts_total": 3,
        "latest_alerts": 3, "previous_alerts": 0, "alerts_delta": 3,
    }, f"告警汇总不对：{_short(out['counts'])}")
    check(tools.metrics_trend(weeks=2, anchor="2026-12-16") == out, "重复调用应确定性一致")
    check(_table_counts(env["db"]) == before, "metrics_trend 不得写表")


def probe_3(tmp):
    env = _fresh(tmp)
    _seed_two_weeks(env["db"])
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
        for needle in ("多周指标趋势", "切换周次", "回到本周", "trend-rows",
                       "效果层（平台互动率中位数）", "需关注告警",
                       "/api/content/trend", "week-anchor"):
            check(needle in html, f"页面缺元素：{needle}")
        status, data = _http(port, "GET", "/api/content/trend?weeks=2&anchor=2026-12-16")
        check(status == 200, f"trend 接口应 200：{status}")
        mod = metrics.build_trend(weeks=2, anchor="2026-12-16")
        check(data == mod, "接口与模块口径不一致")
        check(data["counts"]["latest_alerts"] == 3 and data["counts"]["alerts_delta"] == 3,
              f"接口告警统计不对：{_short(data['counts'])}")
        status, data4 = _http(port, "GET", "/api/content/trend?anchor=2026-12-16")
        check(status == 200 and data4["weeks_requested"] == 4, "默认应返回 4 周")
        status, err = _http(port, "GET", "/api/content/trend?anchor=bad-day")
        check(status == 400 and err == {"error": "invalid_day"}, f"非法 anchor 应 400：{status} {err}")
        for bad in ("0", "13", "abc"):
            status, err = _http(port, "GET", "/api/content/trend?weeks=" + bad)
            check(status == 400 and err == {"error": "invalid_weeks"},
                  f"非法 weeks={bad} 应 400：{status} {err}")
        status, err = _http(port, "POST", "/api/content/trend", {})
        check(status == 405 and err == {"error": "method_not_allowed"}, f"POST 应 405：{status} {err}")
        check(_table_counts(env["db"]) == before, "控制台 trend 读面不得写表")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


_PROBES = {
    "acc-cvl-metrics-trend-1": probe_1,
    "acc-cvl-metrics-trend-2": probe_2,
    "acc-cvl-metrics-trend-3": probe_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_metrics_trend.py <acc-cvl-metrics-trend-* | all>", file=sys.stderr)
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
    with tempfile.TemporaryDirectory(prefix="probe-trend-") as tmp:
        for sid in targets:
            try:
                _PROBES[sid](Path(tmp) / sid)
                print(f"PROBE OK {sid}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"PROBE FAIL {sid}: {type(exc).__name__}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))