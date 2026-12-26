#!/usr/bin/env python3
"""故事探针：add-video-metrics-scorecard 的 3 条场景（24 指标体检 + 基线告警 + 控制台读面）。

  acc-cvl-metrics-scorecard-1  空库：metrics_scorecard 返回四层 24 指标、全部 no_value、0 告警；
                               非法 anchor 返回 invalid_day；只读不写表
  acc-cvl-metrics-scorecard-2  有样本：产出九槽取值、质量/闭环层判定、效果层按平台 28 天基线带判定
                               （健康 / 高于基线 / 需关注），attention 列出跌出基线带的指标；重复调用结果一致
  acc-cvl-metrics-scorecard-3  控制台：GET /api/content/scorecard?anchor= 与模块口径一致，
                               POST 405、非法 anchor 400；首页含「指标体系体检」「需要关注」与 /api/content/scorecard；
                               HTTP 读请求前后各表行数不变

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_metrics_scorecard.py <scenario-id | all>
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

_BOOT = Path(tempfile.mkdtemp(prefix="probe-scorecard-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")
os.environ["VAAS_COOKIE_DIR"] = str(_BOOT / "cookies")

from mcp_server.content_loop import console_server, metrics  # noqa: E402
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = (
    "acc-cvl-metrics-scorecard-1",
    "acc-cvl-metrics-scorecard-2",
    "acc-cvl-metrics-scorecard-3",
)
TOKEN = "probe-scorecard-token"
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


def _seed_baseline_week(db):
    for iid, created in (("p1", "2026-11-01T00:00:00+00:00"),
                         ("p2", "2026-11-01T00:00:00+00:00"),
                         ("p3", "2026-12-29T02:00:00+08:00")):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}), created, created))
    # 回看窗基线：xiaohongshu 0.10（两天，days=28）；douyin 0.10
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p1", "xiaohongshu", "2026-11-30T00:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p2", "xiaohongshu", "2026-12-01T10:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p1", "douyin", "2026-11-30T00:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    # 本周：xiaohongshu 0.16（above_baseline）；douyin 0.0（likes/engagement_rate/like_rate alert）
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "xiaohongshu", "2026-12-29T10:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "douyin", "2026-12-29T11:00:00+08:00", "manual:test", _ok_payload(1000, 0)))
    # 产出一槽：1 支成片 + 1 条分发 + 1 条 lesson
    _exec(db, "INSERT INTO assets (id, slug, type, stage, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("a1", "p3", "video", "rendered", "2026-12-29T09:00:00+08:00", "2026-12-29T09:00:00+08:00"))
    _exec(db, "INSERT INTO distribution (asset_id, platform, url, status, published_at, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("a1", "xiaohongshu", "https://example.invalid/p3", "uploaded",
           "2026-12-29T10:00:00+08:00", "2026-12-29T10:00:00+08:00"))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("n1", "lesson", "p3", json.dumps({"observation": "probe"}), 0.3,
           "2026-12-29T12:00:00+08:00"))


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
    out = tools.metrics_scorecard("2026-12-30")
    check(out["ok"] is True, f"空库应 ok：{_short(out)}")
    check(out["counts"]["total"] == 24, f"应为 24 指标：{_short(out['counts'])}")
    check(out["counts"]["by_state"] == {"no_value": 24}, f"空库应全部 no_value：{_short(out['counts'])}")
    check(out["counts"]["alerts"] == 0 and out["attention"] == [], f"空库不应告警：{_short(out['attention'])}")
    layers = {l["key"]: l for l in out["layers"]}
    check([layers[k]["metrics"].__len__() for k in ("output", "quality", "effect", "loop")] == [9, 3, 10, 2],
          f"四层指标数不对：{_short({k: len(v['metrics']) for k, v in layers.items()})}")
    check([m["key"] for m in layers["output"]["metrics"]] == KPI_KEYS, "产出层九槽顺序不对")
    check(tools.metrics_scorecard("bad") == {"ok": False, "error": "invalid_day"}, "非法 anchor 应报 invalid_day")
    check(_table_counts(env["db"]) == before, "metrics_scorecard 不得写表")


def probe_2(tmp):
    env = _fresh(tmp)
    _seed_baseline_week(env["db"])
    before = _table_counts(env["db"])
    out = tools.metrics_scorecard("2026-12-30")
    check(out["ok"] is True, f"有样本应 ok：{_short(out)}")
    layers = {l["key"]: {m["key"]: m for m in l["metrics"]} for l in out["layers"]}
    check(layers["output"]["topics_picked"]["value"] == 1, "topics_picked 应为 1")
    check(layers["output"]["clips_rendered"]["value"] == 1, "clips_rendered 应为 1")
    check(layers["output"]["distributions_done"]["value"] == 1, "distributions_done 应为 1")
    check(layers["output"]["lessons_distilled"]["value"] == 1, "lessons_distilled 应为 1")
    check(layers["quality"]["evidence_coverage"]["state"] == "healthy", "证据完整率应 healthy")
    check(layers["quality"]["snapshot_ok_rate"]["state"] == "healthy", "快照成功率应 healthy")
    check(layers["loop"]["snapshot_coverage"]["value"] == 1.0, "快照覆盖率应为 1.0")
    check(layers["loop"]["lessons_active"]["value"] == 1
          and layers["loop"]["lessons_active"]["state"] == "no_policy", "有效结论应为 1 / no_policy")
    er = layers["effect"]["engagement_rate"]
    check(er["platforms"]["xiaohongshu"]["state"] == "above_baseline",
          f"xhs 互动率应 above_baseline：{_short(er['platforms']['xiaohongshu'])}")
    check(er["platforms"]["xiaohongshu"]["baseline_days"] == 28, "基线天数应为 28")
    check(er["platforms"]["xiaohongshu"]["band"] == [0.07, 0.13], "xhs 基线带应为 [0.07,0.13]")
    check(er["platforms"]["douyin"]["state"] == "alert", "douyin 互动率应 alert")
    check(er["state"] == "alert", "任一平台告警 → 总体 engagement_rate 应 alert")
    check(layers["effect"]["views"]["state"] == "healthy", "views 总体应 healthy")
    att = {(a["metric"], a["scope"]) for a in out["attention"]}
    check(("engagement_rate", "platform:douyin") in att, f"attention 缺 douyin 互动率：{_short(out['attention'])}")
    check(out["counts"]["alerts"] == len(out["attention"]) == 3,
          f"应有 3 条告警：{_short(out['attention'])}")
    check(len(out["evaluations"]) == 2 * 10 + 5, f"评估数应为 25：{len(out['evaluations'])}")
    again = tools.metrics_scorecard("2026-12-30")
    check(again == out, "同一数据重复调用应确定性一致")
    check(_table_counts(env["db"]) == before, "metrics_scorecard 不得写表")


def probe_3(tmp):
    env = _fresh(tmp)
    _seed_baseline_week(env["db"])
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
        for needle in ("指标体系体检", "需要关注", "scorecard-layers",
                       "/api/content/scorecard", "无告警"):
            check(needle in html, f"页面缺 provider 元素：{needle}")
        status, data = _http(port, "GET", "/api/content/scorecard?anchor=2026-12-30")
        check(status == 200, f"scorecard 接口应 200：{status}")
        mod = metrics.build_scorecard("2026-12-30")
        check(data["week_start"] == "2026-12-28" and data["week_end"] == "2027-01-03",
              "周窗口不对")
        check(data["counts"] == mod["counts"], f"接口与模块 counts 不一致：{_short(data['counts'])}")
        check([l["key"] for l in data["layers"]] == ["output", "quality", "effect", "loop"],
              "接口四层顺序不对")
        status, err = _http(port, "GET", "/api/content/scorecard?anchor=bad-day")
        check(status == 400 and err == {"error": "invalid_day"}, f"非法 anchor 应 400：{status} {err}")
        status, err = _http(port, "POST", "/api/content/scorecard", {})
        check(status == 405 and err == {"error": "method_not_allowed"}, f"POST 应 405：{status} {err}")
        check(_table_counts(env["db"]) == before, "控制台 scorecard 读面不得写表")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


_PROBES = {
    "acc-cvl-metrics-scorecard-1": probe_1,
    "acc-cvl-metrics-scorecard-2": probe_2,
    "acc-cvl-metrics-scorecard-3": probe_3,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_metrics_scorecard.py <acc-cvl-metrics-scorecard-* | all>", file=sys.stderr)
        return 2
    arg = argv[1]
    if arg == "all":
        targets = list(SCENARIOS)
    elif arg in SCENARIOS:
        targets = [arg]
    else:
        print(f"未知场景: {arg}", file=sys.stderr)
        return 2

    ok = True
    for sid in targets:
        try:
            with tempfile.TemporaryDirectory(prefix=f"probe-{sid}-") as tmp:
                _PROBES[sid](tmp)
            print(f"PROBE OK {sid}")
        except ProbeFail as exc:
            ok = False
            print(f"PROBE FAIL {sid}: {exc}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"PROBE FAIL {sid}: {type(exc).__name__}: {exc}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
