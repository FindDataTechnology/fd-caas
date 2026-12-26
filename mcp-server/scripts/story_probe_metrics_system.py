#!/usr/bin/env python3
"""故事探针：add-video-metrics-system 的 5 条场景（M11 指标体系）。

  acc-cvl-metricsys-1   指标字典：四层 24 条、11 字段、九槽 key、互动率公式、计数
  acc-cvl-metricsys-2   派生率：1000/100/20/30/10 → 5 率；views=0 → None；非法 → invalid_metrics
  acc-cvl-metricsys-3   evaluate_metric：基线带 healthy/alert/above_baseline、no_baseline、floor、no_policy、unknown
  acc-cvl-metricsys-4   空库周复盘全 no_data；造数后九槽周合计 == 直接窗口计数、xiaohongshu median 0.16、no_baseline
  acc-cvl-metricsys-5   两周互不串（2026-12-30 vs 2027-01-06）、窗口不重叠、bad-day → invalid_day

用法：
  mcp-server/.venv/bin/python mcp-server/scripts/story_probe_metrics_system.py <scenario-id | all>
"""

import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

MCP_DIR = Path(__file__).resolve().parents[1]
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

_BOOT = Path(tempfile.mkdtemp(prefix="probe-metrics-sys-boot-"))
os.environ["VAAS_DB_PATH"] = str(_BOOT / "vaas.db")

from mcp_server.content_loop import metrics  # noqa: E402
from mcp_server.content_loop.metrics import (  # noqa: E402
    derive_effect_metrics, evaluate_metric, week_window,
)
from mcp_server.db import database  # noqa: E402
from mcp_server.tools import content_loop as tools  # noqa: E402

SCENARIOS = ("acc-cvl-metricsys-1", "acc-cvl-metricsys-2", "acc-cvl-metricsys-3",
             "acc-cvl-metricsys-4", "acc-cvl-metricsys-5")

KPI_KEYS = ["topics_picked", "scripts_done", "clips_rendered", "issues_caught",
            "distributions_done", "replies_sent", "leads_found", "metrics_collected",
            "lessons_distilled"]
REQUIRED_FIELDS = ("key", "name", "layer", "definition", "unit", "grain", "window",
                   "sources", "owner", "polarity", "threshold_policy")


class ProbeFail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise ProbeFail(msg)


def _short(obj, n=400):
    return json.dumps(obj, ensure_ascii=False, default=str)[:n]


def _fresh(tmp):
    tmp = Path(tmp)
    db = tmp / "vaas.db"
    os.environ["VAAS_DB_PATH"] = str(db)
    database.DB_PATH = db
    database.VAAS_ROOT = tmp
    database.init_schema(db)
    return db


def _exec(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _epoch(ts):
    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _ok(views, likes, comments=0, collects=0, shares=0):
    return json.dumps({"status": "ok", "metrics": {"views": views, "likes": likes,
                                                    "comments": comments, "collects": collects,
                                                    "shares": shares}})


def _seed_week(db):
    """CST 2026-12-28..2027-01-03 造数 → 九槽期望 [2,1,1,1,1,1,1,2,2]。"""
    # 旧周行（窗外）
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES ('o1','o1','O1','idea','2026-12-20T09:00:00+08:00','2026-12-20T09:00:00+08:00')")
    # topics ×2（t1 / t2）
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES ('t1','t1','T1','idea','2026-12-28T09:00:00+08:00','2026-12-28T09:00:00+08:00')")
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES ('t2','t2','T2','idea','2026-12-29T09:00:00+08:00','2026-12-29T09:00:00+08:00')")
    # scripts ×1
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, created_at, updated_at)"
              " VALUES ('s1','s1','S1','idea',?,'2026-12-01T09:00:00+08:00','2026-12-30T09:00:00+08:00')",
          (json.dumps({"hook": "x"}),))
    # issues ×1
    _exec(db, "INSERT INTO content_items (id, slug, title, status, review, created_at, updated_at)"
              " VALUES ('i1','i1','I1','produced',?,'2026-12-01T09:00:00+08:00',"
              "'2026-12-01T09:00:00+08:00')",
          (json.dumps({"passed": False, "issues": ["字幕"],
                       "reviewed_at": "2026-12-30T09:00:00+08:00"}),))
    # clips ×1
    _exec(db, "INSERT INTO assets (id, slug, type, stage, created_at) VALUES (?,?,?,?,?)",
          ("a1", "a1", "video", "rendered", "2026-12-30T11:00:00+08:00"))
    # distributions ×1
    _exec(db, "INSERT INTO distribution (asset_id, platform, url, status, published_at)"
              " VALUES ('a1','xiaohongshu','https://x/1','uploaded','2026-12-30T12:00:00+08:00')")
    # replies ×1
    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
              " first_seen_at, last_seen_at, status) VALUES ('th1','t1','xiaohongshu','c1',"
              "'2026-12-30T12:30:00+08:00','2026-12-30T12:30:00+08:00','replied')")
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at)"
              " VALUES ('th1','out','回复','2026-12-30T13:00:00+08:00')")
    # leads ×1
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at)"
              " VALUES ('th1','t1','xiaohongshu','record',?,'2026-12-30T14:00:00+08:00')",
          (json.dumps({"outcome": "escalated"}),))
    # metrics ×2 ok（xiaohongshu 0.16；douyin 0.10）+ 1 error
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES ('t1','xiaohongshu','2026-12-30T15:00:00+08:00','manual:test',?)",
          (_ok(1000, 100, 20, 30, 10),))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES ('t1','douyin','2026-12-30T15:00:00+08:00','manual:test',?)",
          (_ok(500, 50),))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES ('t2','douyin','2026-12-30T15:05:00+08:00','manual:test',?)",
          (json.dumps({"status": "error"}),))
    # lessons ×2
    for nid, day in (("n1", "2026-12-30"), ("n2", "2026-12-31")):
        _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
                  " VALUES (?,?,?,?,?,?)",
              (nid, "lesson", "t1", json.dumps({"observation": nid}), 0.3,
               f"{day}T16:00:00+08:00"))


EXPECTED_WEEK1 = [2, 1, 1, 1, 1, 1, 1, 2, 2]


# ─── 场景 ────────────────────────────────────────────────────────────────────


def probe_1(tmp):
    _fresh(tmp)
    d = tools.metric_dictionary()
    check(d.get("ok") is True, f"ok 应 True，实际 {_short(d)}")
    check([l["key"] for l in d["layers"]] == ["output", "quality", "effect", "loop"],
          f"layers 顺序不符：{_short(d.get('layers'))}")
    ms = d["metrics"]
    check(len(ms) == 24, f"应 24 条，实际 {len(ms)}")
    keys = [m["key"] for m in ms]
    check(len(set(keys)) == 24, "key 有重复")
    for m in ms:
        for f in REQUIRED_FIELDS:
            check(f in m, f"{m.get('key')} 缺字段 {f}")
    out_keys = [m["key"] for m in ms if m["layer"] == "output"]
    check(out_keys == KPI_KEYS, f"output 九槽顺序不符：{out_keys}")
    for k in KPI_KEYS:
        check(k in keys, f"九槽 key 缺 {k}")
    er = next(m for m in ms if m["key"] == "engagement_rate")
    check("(likes + comments + collects + shares) / views" in er["definition"],
          f"engagement_rate definition 不符：{er['definition']}")
    check(d["counts"]["by_layer"] == {"output": 9, "quality": 3, "effect": 10, "loop": 2},
          f"by_layer 不符：{_short(d['counts'])}")


def probe_2(tmp):
    _fresh(tmp)
    out = derive_effect_metrics(
        {"views": 1000, "likes": 100, "comments": 20, "collects": 30, "shares": 10})
    check(out["engagement_rate"] == 0.16 and out["like_rate"] == 0.1
          and out["comment_rate"] == 0.02 and out["collect_rate"] == 0.03
          and out["share_rate"] == 0.01, f"派生率不符：{_short(out)}")
    z = derive_effect_metrics({"views": 0, "likes": 5, "comments": 0, "collects": 0, "shares": 0})
    for k in ("engagement_rate", "like_rate", "comment_rate", "collect_rate", "share_rate"):
        check(z[k] is None, f"views=0 时 {k} 应为 None，实际 {z[k]!r}")
    check(z["likes"] == 5 and z["views"] == 0, f"views=0 基础值应原样：{_short(z)}")
    for bad in ({"likes": 1, "comments": 0, "collects": 0, "shares": 0},
                {"views": 10, "likes": -1, "comments": 0, "collects": 0, "shares": 0}):
        try:
            derive_effect_metrics(bad)
            raise ProbeFail(f"非法入参应抛 invalid_metrics：{_short(bad)}")
        except ValueError as exc:
            check(str(exc) == "invalid_metrics", f"错误文案应 invalid_metrics，实际 {exc}")


def probe_3(tmp):
    _fresh(tmp)

    def st(v, **kw):
        return evaluate_metric("engagement_rate", v, **kw)

    h = st(0.10, baseline_median=0.10, baseline_days=30)
    check(h["state"] == "healthy" and h["band"] == [0.07, 0.13],
          f"0.10 应 healthy/band[0.07,0.13]，实际 {_short(h)}")
    check(st(0.05, baseline_median=0.10, baseline_days=30)["state"] == "alert", "0.05 应 alert")
    check(st(0.30, baseline_median=0.10, baseline_days=30)["state"] == "above_baseline",
          "0.30 应 above_baseline")
    nb = st(0.10, baseline_median=0.10, baseline_days=10)
    check(nb["state"] == "no_baseline" and nb["band"] is None,
          f"days=10 应 no_baseline/band None，实际 {_short(nb)}")
    check(evaluate_metric("evidence_coverage", 0.5)["state"] == "alert",
          "evidence_coverage 0.5 应 alert")
    check(evaluate_metric("topics_picked", 3)["state"] == "no_policy",
          "topics_picked 3 应 no_policy")
    try:
        evaluate_metric("nope", 1)
        raise ProbeFail("未知指标应抛 unknown_metric")
    except ValueError as exc:
        check(str(exc) == "unknown_metric", f"错误文案应 unknown_metric，实际 {exc}")


def probe_4(tmp):
    db = _fresh(tmp)
    empty = tools.metrics_weekly_review("2026-12-30")
    check(empty.get("ok") is True, f"空库 ok 应 True，实际 {_short(empty)}")
    for s in empty["output"]["slots"]:
        check(s["status"] == "no_data" and s["display"] == "无数据" and s["value"] is None,
              f"空库槽 {s.get('key')} 应 no_data/无数据，实际 {_short(s)}")
    check(empty["effect"]["platforms"] == {}, f"空库 platforms 应 {{}}：{_short(empty['effect'])}")
    check(all(empty["quality"][k] is None for k in
              ("evidence_coverage", "review_pass_rate", "snapshot_ok_rate")),
          f"空库 quality 应全 None：{_short(empty['quality'])}")
    check(all(empty["loop"][k] is None for k in ("snapshot_coverage", "lessons_active")),
          f"空库 loop 应全 None：{_short(empty['loop'])}")

    _seed_week(db)
    r = tools.metrics_weekly_review("2026-12-30")
    check(r.get("ok") is True, f"造数 ok 应 True：{_short(r)}")
    check(r["week_start"] == "2026-12-28" and r["week_end"] == "2027-01-03",
          f"周界不符：{r.get('week_start')}..{r.get('week_end')}")
    slots = {s["key"]: s for s in r["output"]["slots"]}
    got = [slots[k]["value"] for k in KPI_KEYS]
    check(got == EXPECTED_WEEK1, f"九槽周合计应 {EXPECTED_WEEK1}，实际 {got}")

    # 直接窗口 SQL 计数（topics）与周合计一致
    w = week_window("2026-12-30")["window"]
    lo, hi = _epoch(w["start"]), _epoch(w["end"])
    conn = sqlite3.connect(str(db))
    try:
        rows = conn.execute("SELECT created_at FROM content_items").fetchall()
    finally:
        conn.close()
    direct = sum(1 for (c,) in rows if c and lo <= _epoch(c) < hi)
    check(direct == slots["topics_picked"]["value"] == 2,
          f"topics 直接窗口计数 {direct} 与周合计 {slots['topics_picked']['value']} 不一致")

    p = r["effect"]["platforms"].get("xiaohongshu")
    check(p is not None and p["items"] == 1 and p["engagement_rate_median"] == 0.16,
          f"xiaohongshu 应 items=1/median 0.16，实际 {_short(p)}")
    check(r["effect"]["snapshots"] == {"ok": 2, "error": 1},
          f"snapshots 应 ok2/error1，实际 {_short(r['effect']['snapshots'])}")
    check(all(k in r["quality"] for k in ("evidence_coverage", "review_pass_rate",
                                          "snapshot_ok_rate")), "quality 三键缺")
    check(all(k in r["loop"] for k in ("snapshot_coverage", "lessons_active")), "loop 两键缺")
    ev = next((e for e in r["evaluations"]
               if e["metric"] == "engagement_rate" and e["scope"] == "platform:xiaohongshu"), None)
    check(ev is not None and ev["state"] == "no_baseline",
          f"xiaohongshu 评估应 no_baseline，实际 {_short(ev)}")


def probe_5(tmp):
    db = _fresh(tmp)
    _seed_week(db)
    a = tools.metrics_weekly_review("2026-12-30")
    b = tools.metrics_weekly_review("2027-01-06")
    check(a["week_start"] == "2026-12-28" and a["week_end"] == "2027-01-03",
          f"第一周界不符：{a['week_start']}..{a['week_end']}")
    check(b["week_start"] == "2027-01-04" and b["week_end"] == "2027-01-10",
          f"第二周界不符：{b['week_start']}..{b['week_end']}")
    wa, wb = a["window"], b["window"]
    check(_epoch(wa["end"]) <= _epoch(wb["start"]) and _epoch(wa["start"]) < _epoch(wa["end"]),
          f"两窗口重叠：{_short(wa)} vs {_short(wb)}")
    b_slots = {s["key"]: s for s in b["output"]["slots"]}
    check([b_slots[k]["value"] for k in KPI_KEYS] == [0] * 9,
          f"第二周九槽应全 0（无次周造数），实际 {[b_slots[k]['value'] for k in KPI_KEYS]}")

    # 次周造数：1 topics + 1 lesson → 第一周不变，第二周见到
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES ('t3','t3','T3','idea','2027-01-05T09:00:00+08:00','2027-01-05T09:00:00+08:00')")
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES ('n3','lesson','t1',?,0.3,'2027-01-06T16:00:00+08:00')",
          (json.dumps({"observation": "n3"}),))
    a2 = tools.metrics_weekly_review("2026-12-30")
    b2 = tools.metrics_weekly_review("2027-01-06")
    a2_slots = {s["key"]: s for s in a2["output"]["slots"]}
    b2_slots = {s["key"]: s for s in b2["output"]["slots"]}
    check([a2_slots[k]["value"] for k in KPI_KEYS] == EXPECTED_WEEK1,
          f"次周造数串入第一周：{[a2_slots[k]['value'] for k in KPI_KEYS]}")
    check(b2_slots["topics_picked"]["value"] == 1 and b2_slots["lessons_distilled"]["value"] == 1,
          f"第二周应 topics=1/lessons=1，实际 {b2_slots['topics_picked']['value']}/"
          f"{b2_slots['lessons_distilled']['value']}")
    check(b2["effect"]["platforms"] == {}, f"第二周 platforms 应空：{_short(b2['effect'])}")

    bad = tools.metrics_weekly_review("bad-day")
    check(bad == {"ok": False, "error": "invalid_day"},
          f"bad-day 应 invalid_day，实际 {_short(bad)}")


_PROBES = {
    "acc-cvl-metricsys-1": probe_1,
    "acc-cvl-metricsys-2": probe_2,
    "acc-cvl-metricsys-3": probe_3,
    "acc-cvl-metricsys-4": probe_4,
    "acc-cvl-metricsys-5": probe_5,
}


def main(argv):
    if len(argv) != 2:
        print("用法: story_probe_metrics_system.py <acc-cvl-* | all>", file=sys.stderr)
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
    raise SystemExit(main(sys.argv))