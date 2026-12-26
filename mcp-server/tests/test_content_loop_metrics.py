"""M11 add-video-metrics-system（模块层）：字典/派生/判定/周窗口/周复盘（tmp sqlite，SQL 造数）。"""

import copy
import json
import sqlite3
from datetime import datetime, timezone

import pytest

from mcp_server.content_loop import metrics
from mcp_server.db import database

REQUIRED_FIELDS = ("key", "name", "layer", "definition", "unit", "grain", "window",
                   "sources", "owner", "polarity", "threshold_policy")
KPI_KEYS = ["topics_picked", "scripts_done", "clips_rendered", "issues_caught",
            "distributions_done", "replies_sent", "leads_found", "metrics_collected",
            "lessons_distilled"]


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


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    return {"db": db}


# ─── 字典 ─────────────────────────────────────────────────────────────────────


def test_metric_dictionary_shape():
    d = metrics.metric_dictionary()
    assert [l["key"] for l in d["layers"]] == ["output", "quality", "effect", "loop"]
    assert len(d["metrics"]) == 24
    keys = [m["key"] for m in d["metrics"]]
    assert len(set(keys)) == 24
    for m in d["metrics"]:
        for f in REQUIRED_FIELDS:
            assert f in m, (m.get("key"), f)
    assert d["counts"] == {"total": 24, "by_layer": {"output": 9, "quality": 3, "effect": 10, "loop": 2}}
    out = [m["key"] for m in d["metrics"] if m["layer"] == "output"]
    assert out == KPI_KEYS
    eff = [m["key"] for m in d["metrics"] if m["layer"] == "effect"]
    assert eff == list(metrics.METRIC_KEYS) + list(metrics.DERIVED_KEYS)
    er = next(m for m in d["metrics"] if m["key"] == "engagement_rate")
    assert "(likes + comments + collects + shares) / views" in er["definition"]
    by_key = {m["key"]: m for m in d["metrics"]}
    assert by_key["evidence_coverage"]["floor"] == 1.0
    assert by_key["snapshot_ok_rate"]["floor"] == 0.9
    assert by_key["topics_picked"]["threshold_policy"] == "record_only"


def test_metric_dictionary_is_deep_copy():
    first = metrics.metric_dictionary()
    first["metrics"][0]["name"] = "改坏"
    first["layers"][0]["name"] = "改坏"
    second = metrics.metric_dictionary()
    assert second["metrics"][0]["name"] == "立项选题"
    assert second["layers"][0]["name"] == "产出层"


# ─── 派生 ─────────────────────────────────────────────────────────────────────


def test_derive_effect_metrics():
    out = metrics.derive_effect_metrics(
        {"views": 1000, "likes": 100, "comments": 20, "collects": 30, "shares": 10, "extra": 1})
    assert out == {"views": 1000, "likes": 100, "comments": 20, "collects": 30, "shares": 10,
                   "engagement_rate": 0.16, "like_rate": 0.1, "comment_rate": 0.02,
                   "collect_rate": 0.03, "share_rate": 0.01}
    assert "extra" not in out


def test_derive_effect_metrics_zero_views():
    out = metrics.derive_effect_metrics(
        {"views": 0, "likes": 2, "comments": 1, "collects": 0, "shares": 0})
    for k in metrics.DERIVED_KEYS:
        assert out[k] is None
    assert out["likes"] == 2 and out["views"] == 0


@pytest.mark.parametrize("bad", [
    {"likes": 1, "comments": 0, "collects": 0, "shares": 0},
    {"views": 100, "likes": True, "comments": 0, "collects": 0, "shares": 0},
    {"views": 100, "likes": "100", "comments": 0, "collects": 0, "shares": 0},
    {"views": 100, "likes": -1, "comments": 0, "collects": 0, "shares": 0},
    {"views": float("nan"), "likes": 0, "comments": 0, "collects": 0, "shares": 0},
    "not-a-mapping",
])
def test_derive_effect_metrics_invalid(bad):
    with pytest.raises(ValueError) as exc:
        metrics.derive_effect_metrics(bad)
    assert str(exc.value) == "invalid_metrics"


# ─── evaluate_metric ──────────────────────────────────────────────────────────


def test_evaluate_metric_baseline_band():
    def ev(v, **kw):
        return metrics.evaluate_metric("engagement_rate", v, **kw)

    h = ev(0.10, baseline_median=0.10, baseline_days=30)
    assert h["state"] == "healthy" and h["band"] == [0.07, 0.13]
    assert h["policy"] == "baseline_band" and h["polarity"] == "higher"
    assert ev(0.05, baseline_median=0.10, baseline_days=30)["state"] == "alert"
    assert ev(0.30, baseline_median=0.10, baseline_days=30)["state"] == "above_baseline"
    nb = ev(0.10, baseline_median=0.10, baseline_days=10)
    assert nb["state"] == "no_baseline" and nb["band"] is None
    assert ev(None, baseline_median=0.10, baseline_days=30)["state"] == "no_value"


def test_evaluate_metric_floor_and_record_only():
    assert metrics.evaluate_metric("evidence_coverage", 0.5)["state"] == "alert"
    assert metrics.evaluate_metric("evidence_coverage", 1.0)["state"] == "healthy"
    assert metrics.evaluate_metric("snapshot_ok_rate", 0.9)["state"] == "healthy"
    assert metrics.evaluate_metric("snapshot_ok_rate", 0.89)["state"] == "alert"
    assert metrics.evaluate_metric("topics_picked", 3)["state"] == "no_policy"
    assert metrics.evaluate_metric("topics_picked", None)["state"] == "no_value"
    with pytest.raises(ValueError) as exc:
        metrics.evaluate_metric("nope", 1)
    assert str(exc.value) == "unknown_metric"


def test_evaluate_metric_polarity_lower(monkeypatch):
    d = metrics._METRIC_INDEX["engagement_rate"]
    monkeypatch.setitem(d, "polarity", "lower")
    hi = metrics.evaluate_metric("engagement_rate", 0.30, baseline_median=0.10, baseline_days=30)
    assert hi["state"] == "alert" and hi["polarity"] == "lower"
    lo = metrics.evaluate_metric("engagement_rate", 0.05, baseline_median=0.10, baseline_days=30)
    assert lo["state"] == "below_baseline"
    mid = metrics.evaluate_metric("engagement_rate", 0.10, baseline_median=0.10, baseline_days=30)
    assert mid["state"] == "healthy"


# ─── week_window ──────────────────────────────────────────────────────────────


def test_week_window_anchors():
    w = metrics.week_window("2026-12-30")
    assert w["week_start"] == "2026-12-28" and w["week_end"] == "2027-01-03"
    assert w["window"] == {"start": "2026-12-27T16:00:00+00:00",
                          "end": "2027-01-03T16:00:00+00:00"}
    w2 = metrics.week_window("2027-01-06")
    assert w2["week_start"] == "2027-01-04" and w2["week_end"] == "2027-01-10"
    # now 2026-12-31T20:00Z = CST 2027-01-01（周五）→ 同一周 12-28..01-03
    w3 = metrics.week_window(None, now="2026-12-31T20:00:00+00:00")
    assert w3["anchor"] == "2027-01-01"
    assert w3["week_start"] == "2026-12-28" and w3["week_end"] == "2027-01-03"


@pytest.mark.parametrize("bad", ["2026-13-01", "20261230", "bad-day", "2026-12-30T00:00:00"])
def test_week_window_invalid_day(bad):
    with pytest.raises(ValueError) as exc:
        metrics.week_window(bad)
    assert str(exc.value) == "invalid_day"


def test_week_window_invalid_now():
    with pytest.raises(ValueError) as exc:
        metrics.week_window("2026-12-30", now="bad")
    assert str(exc.value) == "invalid_now"


# ─── 空库 ─────────────────────────────────────────────────────────────────────


def test_weekly_review_empty_db(env):
    r = metrics.weekly_review("2026-12-30")
    assert r["week_start"] == "2026-12-28" and r["week_end"] == "2027-01-03"
    assert len(r["output"]["slots"]) == 9
    for s in r["output"]["slots"]:
        assert s["status"] == "no_data" and s["value"] is None and s["display"] == "无数据"
    assert r["output"]["counts"] == {"slots_total": 9, "ok": 0, "no_data": 9}
    assert r["effect"]["platforms"] == {}
    assert r["effect"]["snapshots"] == {"ok": 0, "error": 0}
    assert r["quality"] == {"evidence_coverage": None, "review_pass_rate": None,
                            "snapshot_ok_rate": None}
    assert r["loop"] == {"snapshot_coverage": None, "lessons_active": None}
    assert len(r["evaluations"]) == 5
    assert all(e["state"] == "no_value" for e in r["evaluations"])


# ─── 造数周（CST 2026-12-28..2027-01-03）──────────────────────────────────────


def _seed_week(db):
    # content_items：topics 2 / scripts 1 / issues 1 + 两个边界（前一天 23:59、下周一 00:00）
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("t1", "t1", "T1", "idea", "2026-12-28T09:00:00+08:00", "2026-12-28T09:00:00+08:00"))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("t2", "t2", "T2", "idea", "2026-12-29T09:00:00+08:00", "2026-12-29T09:00:00+08:00"))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?,?)",
          ("s1", "s1", "S1", "idea", json.dumps({"hook": "x"}),
           "2026-12-20T09:00:00+08:00", "2026-12-30T09:00:00+08:00"))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, review, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?,?)",
          ("i1", "i1", "I1", "produced",
           json.dumps({"passed": False, "issues": ["字幕错字"],
                       "reviewed_at": "2026-12-30T09:00:00+08:00"}),
           "2026-12-20T09:00:00+08:00", "2026-12-20T09:00:00+08:00"))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("b1", "b1", "B1", "idea", "2026-12-27T23:59:00+08:00", "2026-12-27T23:59:00+08:00"))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("b2", "b2", "B2", "idea", "2027-01-04T00:00:00+08:00", "2027-01-04T00:00:00+08:00"))

    # clips_rendered：1 个视频在周内 + 1 个边界视频 + 1 个图片（类型不符）
    _exec(db, "INSERT INTO assets (id, slug, type, stage, created_at) VALUES (?,?,?,?,?)",
          ("a1", "a1", "video", "rendered", "2026-12-30T11:00:00+08:00"))
    _exec(db, "INSERT INTO assets (id, slug, type, stage, created_at) VALUES (?,?,?,?,?)",
          ("ab", "ab", "video", "rendered", "2026-12-27T23:59:00+08:00"))
    _exec(db, "INSERT INTO assets (id, slug, type, stage, created_at) VALUES (?,?,?,?,?)",
          ("ai", "ai", "image", "rendered", "2026-12-30T11:00:00+08:00"))

    # distributions_done：1
    _exec(db, "INSERT INTO distribution (asset_id, platform, url, status, published_at)"
              " VALUES (?,?,?,?,?)",
          ("a1", "xiaohongshu", "https://x/1", "uploaded", "2026-12-30T12:00:00+08:00"))

    # replies_sent：1（out+sent 在周内）；草稿（sent NULL）与 in 方向不计
    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
              " first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?)",
          ("th1", "t1", "xiaohongshu", "c1", "2026-12-30T12:30:00+08:00",
           "2026-12-30T12:30:00+08:00", "replied"))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at)"
              " VALUES (?,?,?,?)",
          ("th1", "out", "回复", "2026-12-30T13:00:00+08:00"))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at)"
              " VALUES (?,?,?,?)",
          ("th1", "out", "草稿", None))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at)"
              " VALUES (?,?,?,?)",
          ("th1", "in", "评论", "2026-12-30T13:00:00+08:00"))

    # leads_found：1（record+escalated 在周内）；drafted 不计
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("th1", "t1", "xiaohongshu", "record",
           json.dumps({"outcome": "escalated", "note": "高意向"}), "2026-12-30T14:00:00+08:00"))
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("th1", "t1", "xiaohongshu", "drafted", json.dumps({"message_id": 1}),
           "2026-12-30T14:00:00+08:00"))

    # metrics_collected：1 条 ok 快照在周内（也是 effect 的数据）
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("t1", "xiaohongshu", "2026-12-30T15:00:00+08:00", "manual:test",
           json.dumps({"status": "ok", "metrics": {"views": 1000, "likes": 100, "comments": 20,
                                                    "collects": 30, "shares": 10}})))

    # lessons_distilled：2（lesson 在周内）；profile 不计
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("n1", "lesson", "t1", json.dumps({"observation": "a"}), 0.3,
           "2026-12-30T16:00:00+08:00"))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("n2", "lesson", "t1", json.dumps({"observation": "b"}), 0.3,
           "2026-12-31T16:00:00+08:00"))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("n3", "profile", "t1", json.dumps({"x": 1}), 0.3,
           "2026-12-30T16:00:00+08:00"))


def _epoch(ts):
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _direct_count(db, table, column, where=""):
    w = metrics.week_window("2026-12-30")["window"]
    lo, hi = _epoch(w["start"]), _epoch(w["end"])
    conn = sqlite3.connect(str(db))
    try:
        sql = f"SELECT {column} FROM {table}" + (f" WHERE {where}" if where else "")
        rows = conn.execute(sql).fetchall()
    finally:
        conn.close()
    n = 0
    for (val,) in rows:
        if val is None:
            continue
        try:
            ep = _epoch(str(val))
        except ValueError:
            continue
        if lo <= ep < hi:
            n += 1
    return n


def test_weekly_review_seeded_week(env):
    _seed_week(env["db"])
    r = metrics.weekly_review("2026-12-30")
    slots = {s["key"]: s for s in r["output"]["slots"]}
    assert [slots[k]["value"] for k in KPI_KEYS] == [2, 1, 1, 1, 1, 1, 1, 1, 2]
    for k in KPI_KEYS:
        assert slots[k]["status"] == "ok" and slots[k]["display"] == str(slots[k]["value"])
    assert r["output"]["counts"] == {"slots_total": 9, "ok": 9, "no_data": 0}
    # 与按周窗口直接 SQL 计数一致（topics：t1/t2=2，边界 b1/b2 不命中）
    assert slots["topics_picked"]["value"] == _direct_count(env["db"], "content_items", "created_at") == 2
    assert slots["clips_rendered"]["value"] == _direct_count(env["db"], "assets", "created_at", "type='video'")
    assert slots["distributions_done"]["value"] == _direct_count(env["db"], "distribution", "published_at")
    # effect 只认合法 ok 快照 → xiaohongshu 1 条，median 0.16
    assert r["effect"]["snapshots"] == {"ok": 1, "error": 0}
    p = r["effect"]["platforms"]["xiaohongshu"]
    assert p["items"] == 1 and p["engagement_rate_median"] == 0.16
    assert p["baseline"] == {"median": None, "days": 0}
    assert p["state"] == "no_baseline"
    # 新周互不串：同一批行按次周读不到
    nxt = metrics.weekly_review("2027-01-06")
    nslots = {s["key"]: s for s in nxt["output"]["slots"]}
    assert [nslots[k]["value"] for k in KPI_KEYS] == [1, 0, 0, 0, 0, 0, 0, 0, 0]
    # 给次周插 1 条 topics → 第一周不变
    _exec(env["db"], "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)",
          ("t3", "t3", "T3", "idea", "2027-01-05T09:00:00+08:00", "2027-01-05T09:00:00+08:00"))
    again = metrics.weekly_review("2026-12-30")
    assert {s["key"]: s["value"] for s in again["output"]["slots"]}["topics_picked"] == 2
    after = {s["key"]: s["value"] for s in metrics.weekly_review("2027-01-06")["output"]["slots"]}
    assert after["topics_picked"] == 2  # 次周：b2 + t3


# ─── effect 细节 ──────────────────────────────────────────────────────────────


def _ok_payload(views, likes, comments=0, collects=0, shares=0):
    return json.dumps({"status": "ok", "metrics": {"views": views, "likes": likes,
                                                    "comments": comments, "collects": collects,
                                                    "shares": shares}})


def test_effect_latest_per_item_platform_error_and_zero_views(env):
    db = env["db"]
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("e1", "e1", "E1", "published", "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00"))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("e1", "xiaohongshu", "2026-12-29T10:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    r1 = metrics.weekly_review("2026-12-30")
    assert r1["effect"]["platforms"]["xiaohongshu"]["items"] == 1
    assert r1["effect"]["platforms"]["xiaohongshu"]["engagement_rate_median"] == 0.16

    # 同 item 更新一条（views=2000, likes=100 → 0.05）→ 取最新
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("e1", "xiaohongshu", "2026-12-30T10:00:00+08:00", "manual:test", _ok_payload(2000, 100)))
    r2 = metrics.weekly_review("2026-12-30")
    assert r2["effect"]["platforms"]["xiaohongshu"]["engagement_rate_median"] == 0.05

    # error 快照 → snapshots.error==1，不进平台
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("e1", "xiaohongshu", "2026-12-30T11:00:00+08:00", "manual:test",
           json.dumps({"status": "error", "metrics": None})))
    r3 = metrics.weekly_review("2026-12-30")
    assert r3["effect"]["snapshots"] == {"ok": 2, "error": 1}
    assert r3["effect"]["platforms"]["xiaohongshu"]["items"] == 1

    # views=0 ok 快照（另一条 item）→ items 计入但率不计入 median
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("e2", "e2", "E2", "published", "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00"))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("e2", "xiaohongshu", "2026-12-30T12:00:00+08:00", "manual:test", _ok_payload(0, 0)))
    r4 = metrics.weekly_review("2026-12-30")
    p = r4["effect"]["platforms"]["xiaohongshu"]
    assert p["items"] == 2 and p["engagement_rate_median"] == 0.05


def test_effect_baseline_days_and_state(env):
    db = env["db"]
    for iid in ("b1", "b2", "w1"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
                  " VALUES (?,?,?,?,?,?)",
              (iid, iid, iid, "published", "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    # 本周：0.16
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("w1", "xiaohongshu", "2026-12-29T10:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    # 回看窗只有 2026-12-01（CST）→ days 27 → no_baseline
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("b1", "xiaohongshu", "2026-12-01T10:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    r1 = metrics.weekly_review("2026-12-30")
    p1 = r1["effect"]["platforms"]["xiaohongshu"]
    assert p1["baseline"] == {"median": 0.1, "days": 27}
    assert p1["state"] == "no_baseline"
    ev1 = next(e for e in r1["evaluations"] if e["scope"] == "platform:xiaohongshu")
    assert ev1["state"] == "no_baseline" and ev1["metric"] == "engagement_rate"

    # 再往前放 2026-11-30 00:00 CST（回看窗起点，含）→ days 28，基线 median 0.10，本周 0.16 → above_baseline
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("b2", "xiaohongshu", "2026-11-30T00:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    r2 = metrics.weekly_review("2026-12-30")
    p2 = r2["effect"]["platforms"]["xiaohongshu"]
    assert p2["baseline"] == {"median": 0.1, "days": 28}
    assert p2["state"] == "above_baseline"
    ev2 = next(e for e in r2["evaluations"] if e["scope"] == "platform:xiaohongshu")
    assert ev2["state"] == "above_baseline" and ev2["band"] == [0.07, 0.13]
    # evaluations 顺序：平台按名升序在前，随后 5 个周评估
    assert [e["metric"] for e in r2["evaluations"]] == [
        "engagement_rate", "evidence_coverage", "review_pass_rate", "snapshot_ok_rate",
        "snapshot_coverage", "lessons_active"]
    assert [e["scope"] for e in r2["evaluations"][1:]] == ["week"] * 5


# ─── quality / loop ───────────────────────────────────────────────────────────


def test_quality_rates(env):
    db = env["db"]
    # 4 条 item：2 条带非空 evidence，2 条无；2 条有 review（1 true 1 false），2 条无
    rows = [
        ("q1", "published", json.dumps({"src": "x"}), json.dumps({"passed": True})),
        ("q2", "published", json.dumps({"src": "y"}), json.dumps({"passed": False, "issues": ["x"]})),
        ("q3", "idea", None, None),
        ("q4", "idea", "{}", None),
    ]
    for iid, status, ev, rv in rows:
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence, review,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
              (iid, iid, iid, status, ev, rv, "2026-12-01T00:00:00+00:00",
               "2026-12-01T00:00:00+00:00"))
    # 窗口内 2 ok + 1 error → snapshot_ok_rate = 2/3 → 0.6667
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("q1", "xiaohongshu", "2026-12-29T10:00:00+08:00", "manual:test", _ok_payload(100, 10)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("q2", "xiaohongshu", "2026-12-29T11:00:00+08:00", "manual:test", _ok_payload(100, 10)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("q2", "xiaohongshu", "2026-12-29T12:00:00+08:00", "manual:test", json.dumps({"status": "error"})))
    r = metrics.weekly_review("2026-12-30")
    assert r["quality"] == {"evidence_coverage": 0.5, "review_pass_rate": 0.5,
                            "snapshot_ok_rate": 0.6667}
    # 已发布 2 条（q1 ok 快照在库 ✓，q2 没有合法 ok 快照？ q2 有 ok 快照 → 两条都覆盖 → 1.0）
    assert r["loop"]["snapshot_coverage"] == 1.0
    # 无 lesson 行 → None
    assert r["loop"]["lessons_active"] is None


def test_loop_snapshot_coverage_and_lessons_active(env):
    db = env["db"]
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("p1", "p1", "P1", "published", "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00"))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          ("p2", "p2", "P2", "published", "2026-12-01T00:00:00+00:00", "2026-12-01T00:00:00+00:00"))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p1", "xiaohongshu", "2026-11-01T10:00:00+00:00", "manual:test", _ok_payload(100, 10)))
    r = metrics.weekly_review("2026-12-30")
    assert r["loop"]["snapshot_coverage"] == 0.5  # p1 有 ok 快照（不限窗口），p2 无

    # lesson：1 有效（无 expires_at）/ 1 过期 / 1 未过期（expires_at 在 now 之后）
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("l1", "lesson", "p1", json.dumps({"observation": "a"}), 0.3,
           "2026-12-01T00:00:00+00:00"))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("l2", "lesson", "p1", json.dumps({"observation": "b", "expires_at": "2026-12-10T00:00:00+00:00"}),
           0.3, "2026-12-01T00:00:00+00:00"))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, created_at)"
              " VALUES (?,?,?,?,?,?)",
          ("l3", "lesson", "p1", json.dumps({"observation": "c", "expires_at": "2027-06-01T00:00:00+00:00"}),
           0.3, "2026-12-01T00:00:00+00:00"))
    r2 = metrics.weekly_review("2026-12-30", now="2026-12-30T00:00:00+00:00")
    assert r2["loop"]["lessons_active"] == 2

    # 全部过期 → 0（而不是 None）
    _exec(db, "DELETE FROM content_notes WHERE id IN ('l1','l3')")
    r3 = metrics.weekly_review("2026-12-30", now="2026-12-30T00:00:00+00:00")
    assert r3["loop"]["lessons_active"] == 0


# ─── 只读 / 缺表 ──────────────────────────────────────────────────────────────


def test_weekly_review_is_read_only(env):
    _seed_week(env["db"])
    before = _table_counts(env["db"])
    metrics.weekly_review("2026-12-30")
    metrics.metric_dictionary()
    assert _table_counts(env["db"]) == before


def test_missing_tables_do_not_raise(tmp_path, monkeypatch):
    db = tmp_path / "partial.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("CREATE TABLE content_items (id TEXT PRIMARY KEY, slug TEXT, title TEXT,"
                     " status TEXT, source_evidence JSON, review JSON, script JSON,"
                     " created_at TEXT, updated_at TEXT)")
        conn.execute("INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
                     " VALUES ('x1','x1','X1','idea','2026-12-29T10:00:00+08:00',"
                     "'2026-12-29T10:00:00+08:00')")
        conn.commit()
    finally:
        conn.close()
    r = metrics.weekly_review("2026-12-30")
    slots = {s["key"]: s for s in r["output"]["slots"]}
    assert slots["topics_picked"]["status"] == "ok" and slots["topics_picked"]["value"] == 1
    for k in ("clips_rendered", "distributions_done", "replies_sent", "leads_found",
              "metrics_collected", "lessons_distilled"):
        assert slots[k]["status"] == "no_data" and slots[k]["value"] is None
    assert r["effect"]["platforms"] == {}
    assert r["quality"]["snapshot_ok_rate"] is None
    assert r["loop"] == {"snapshot_coverage": None, "lessons_active": None}

# ─── 指标体检 scorecard（add-video-metrics-scorecard）────────────────────────


def test_scorecard_empty_db(env):
    r = metrics.build_scorecard("2026-12-30")
    assert r["version"] == metrics.SCORECARD_VERSION == 1
    assert r["anchor"] == "2026-12-30"
    assert r["week_start"] == "2026-12-28" and r["week_end"] == "2027-01-03"
    assert r["counts"] == {
        "total": 24,
        "by_layer": {"output": 9, "quality": 3, "effect": 10, "loop": 2},
        "by_state": {"no_value": 24},
        "alerts": 0,
    }
    assert [l["key"] for l in r["layers"]] == ["output", "quality", "effect", "loop"]
    assert [l["name"] for l in r["layers"]] == ["产出层", "质量层", "效果层", "闭环层"]
    assert [l["metrics"].__len__() for l in r["layers"]] == [9, 3, 10, 2]
    flat = [m for l in r["layers"] for m in l["metrics"]]
    assert [m["key"] for m in flat if m["layer"] == "output"] == KPI_KEYS
    for m in flat:
        assert m["state"] == "no_value"
        assert m["value"] is None and m["display"] == "—"
        assert m["definition"] and m["owner"] and m["unit"]
        if m["layer"] == "effect":
            assert m["platforms"] == {}
    assert r["attention"] == []
    assert len(r["evaluations"]) == 5
    assert all(e["scope"] == "week" and e["state"] == "no_value" for e in r["evaluations"])
    assert r["evaluations"][-5:] and [e["metric"] for e in r["evaluations"]] == list(
        metrics.WEEK_EVALUATED_KEYS
    )


def test_scorecard_invalid_day(env):
    with pytest.raises(ValueError) as exc:
        metrics.build_scorecard("bad-day")
    assert str(exc.value) == "invalid_day"


def test_scorecard_seeded_week(env):
    _seed_week(env["db"])
    r = metrics.build_scorecard("2026-12-30")
    layers = {l["key"]: {m["key"]: m for m in l["metrics"]} for l in r["layers"]}
    output = layers["output"]
    assert [output[k]["value"] for k in KPI_KEYS] == [2, 1, 1, 1, 1, 1, 1, 1, 2]
    assert all(output[k]["state"] == "no_policy" for k in KPI_KEYS)
    assert output["topics_picked"]["display"] == "2"

    quality = layers["quality"]
    assert quality["evidence_coverage"]["value"] == 0.0
    assert quality["evidence_coverage"]["state"] == "alert"
    assert quality["evidence_coverage"]["display"] == "0.0%"
    assert quality["review_pass_rate"]["state"] == "no_policy"
    assert quality["snapshot_ok_rate"]["state"] == "healthy"
    loop = layers["loop"]
    assert loop["snapshot_coverage"]["value"] is None
    assert loop["snapshot_coverage"]["state"] == "no_value"
    assert loop["lessons_active"]["value"] == 2
    assert loop["lessons_active"]["state"] == "no_policy"

    effect = layers["effect"]
    er = effect["engagement_rate"]
    assert er["value"] == 0.16 and er["display"] == "16.0%"
    assert er["state"] == "no_baseline"
    pf = er["platforms"]["xiaohongshu"]
    assert pf == {
        "value": 0.16, "display": "16.0%", "state": "no_baseline",
        "baseline_median": None, "baseline_days": 0, "band": None, "items": 1,
    }
    assert effect["views"]["display"] == "1000"
    assert effect["views"]["value"] == 1000

    assert r["counts"]["by_state"] == {
        "alert": 1, "healthy": 1, "no_baseline": 10, "no_policy": 11, "no_value": 1,
    }
    assert r["counts"]["alerts"] == 1
    assert len(r["attention"]) == 1
    att = r["attention"][0]
    assert att["metric"] == "evidence_coverage" and att["scope"] == "week"
    assert att["layer"] == "quality" and att["state"] == "alert"
    assert att["display"] == "0.0%"

    # 1 个平台 × 10 效果指标 + 5 个周评估
    assert len(r["evaluations"]) == 15
    assert [e["metric"] for e in r["evaluations"][:10]] == list(metrics.EFFECT_KEYS)
    assert {e["scope"] for e in r["evaluations"][:10]} == {"platform:xiaohongshu"}
    assert [e["scope"] for e in r["evaluations"][10:]] == ["week"] * 5


def test_scorecard_effect_baseline_and_alert(env):
    db = env["db"]
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}),
               "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    # 回看窗：xiaohongshu 基线 0.10（两天，days=28）；douyin 基线 0.10
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p1", "xiaohongshu", "2026-11-30T00:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p2", "xiaohongshu", "2026-12-01T10:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p1", "douyin", "2026-11-30T00:00:00+08:00", "manual:test", _ok_payload(1000, 100)))
    # 本周：xiaohongshu 0.16（above_baseline）；douyin 0.0（alert）
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "xiaohongshu", "2026-12-29T10:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "douyin", "2026-12-29T11:00:00+08:00", "manual:test", _ok_payload(1000, 0)))

    r = metrics.build_scorecard("2026-12-30")
    layers = {l["key"]: {m["key"]: m for m in l["metrics"]} for l in r["layers"]}
    er = layers["effect"]["engagement_rate"]
    assert er["state"] == "alert"  # 任一平台告警 → 总体 alert
    assert er["platforms"]["xiaohongshu"]["state"] == "above_baseline"
    assert er["platforms"]["xiaohongshu"]["baseline_median"] == 0.1
    assert er["platforms"]["xiaohongshu"]["baseline_days"] == 28
    assert er["platforms"]["xiaohongshu"]["band"] == [0.07, 0.13]
    assert er["platforms"]["douyin"]["state"] == "alert"
    assert er["platforms"]["douyin"]["band"] == [0.07, 0.13]
    # 非率指标同样按基线带判定：views 本周 1000=基线 → healthy；douyin views 也 healthy
    assert layers["effect"]["views"]["platforms"]["xiaohongshu"]["state"] == "healthy"
    assert layers["effect"]["views"]["state"] == "healthy"

    assert layers["quality"]["evidence_coverage"]["state"] == "healthy"
    assert layers["loop"]["snapshot_coverage"]["value"] == 1.0
    # 口径复用 weekly_review：snapshot_coverage 按 baseline_band 判定但周评估不带基线 → no_baseline
    assert layers["loop"]["snapshot_coverage"]["state"] == "no_baseline"
    # 告警：douyin 的点赞数 / 互动率 / 点赞率跌出基线带（views 等其余指标健康）
    assert [(a["metric"], a["scope"], a["state"]) for a in r["attention"]] == [
        ("likes", "platform:douyin", "alert"),
        ("engagement_rate", "platform:douyin", "alert"),
        ("like_rate", "platform:douyin", "alert"),
    ]
    assert r["counts"]["alerts"] == 3
    er_att = next(a for a in r["attention"] if a["metric"] == "engagement_rate")
    assert er_att["band"] == [0.07, 0.13]
    assert er_att["display"] == "0.0%"


def test_scorecard_is_read_only(env):
    _seed_week(env["db"])
    before = _table_counts(env["db"])
    metrics.build_scorecard("2026-12-30")
    assert _table_counts(env["db"]) == before


# ─── add-video-metrics-trend：多周指标趋势 ───────────────────────────────────


def test_trend_empty_db(env):
    r = metrics.build_trend(weeks=3, anchor="2026-12-30")
    assert r["version"] == 1
    assert r["anchor"] == "2026-12-30"
    assert r["weeks_requested"] == 3
    assert [w["week_start"] for w in r["weeks"]] == [
        "2026-12-14", "2026-12-21", "2026-12-28",
    ]
    assert [w["week_end"] for w in r["weeks"]] == [
        "2026-12-20", "2026-12-27", "2027-01-03",
    ]
    assert [w["is_anchor_week"] for w in r["weeks"]] == [False, False, True]
    for w in r["weeks"]:
        assert w["output"]["slots_ok"] == 0
        assert w["output"]["slots_total"] == 9
        assert set(w["output"]["slots"]) == set(KPI_KEYS)
        assert w["platforms"] == {}
        assert w["alerts"] == []
        assert w["alerts_count"] == 0
        assert w["by_state"] == {"no_value": 24}
        assert w["quality"] == {
            "evidence_coverage": None, "review_pass_rate": None, "snapshot_ok_rate": None,
        }
        assert w["loop"] == {"snapshot_coverage": None, "lessons_active": None}
        assert w["snapshots"] == {"ok": 0, "error": 0}
    assert r["platforms"] == []
    assert r["series"]["weeks"] == [
        {"week_start": "2026-12-14", "week_end": "2026-12-20",
         "is_anchor_week": False, "alerts_count": 0},
        {"week_start": "2026-12-21", "week_end": "2026-12-27",
         "is_anchor_week": False, "alerts_count": 0},
        {"week_start": "2026-12-28", "week_end": "2027-01-03",
         "is_anchor_week": True, "alerts_count": 0},
    ]
    assert r["series"]["platforms"] == []
    assert r["counts"] == {
        "weeks": 3,
        "weeks_with_alerts": 0,
        "alerts_total": 0,
        "latest_alerts": 0,
        "previous_alerts": 0,
        "alerts_delta": 0,
    }


def test_trend_default_weeks_and_single_week(env):
    r = metrics.build_trend(anchor="2026-12-30")
    assert r["weeks_requested"] == 4
    assert len(r["weeks"]) == 4
    one = metrics.build_trend(weeks=1, anchor="2026-12-30")
    assert len(one["weeks"]) == 1 and one["weeks"][0]["is_anchor_week"] is True
    assert one["counts"]["previous_alerts"] is None
    assert one["counts"]["alerts_delta"] is None


def test_trend_invalid_input(env):
    for bad in (0, -1, 13, True, False, "4", 2.0, None):
        with pytest.raises(ValueError) as exc:
            metrics.build_trend(weeks=bad, anchor="2026-12-30")
        assert str(exc.value) == "invalid_weeks", bad
    with pytest.raises(ValueError) as exc:
        metrics.build_trend(anchor="bad-day")
    assert str(exc.value) == "invalid_day"


def test_trend_multi_week_baseline_alert_and_read_only(env):
    db = env["db"]
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}),
               "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    # 基线起点 11-16：三平台同 0.16，保证 12-14 周基线天数 28
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "xiaohongshu", "2026-11-16T08:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    # 上一周 12-07：p1/p2 快照，互动率 0.16，无告警
    for iid in ("p1", "p2"):
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "xiaohongshu", "2026-12-08T10:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
    # 本周 12-14：p3 点赞 50 → 互动率 0.11 < 0.16*0.7=0.112，点赞数/点赞率/互动率 3 条告警
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "xiaohongshu", "2026-12-15T10:00:00+08:00", "manual:test", _ok_payload(1000, 50, 20, 30, 10)))
    before = _table_counts(db)
    r = metrics.build_trend(weeks=2, anchor="2026-12-16")
    assert _table_counts(db) == before

    assert [w["week_start"] for w in r["weeks"]] == ["2026-12-07", "2026-12-14"]
    prev, latest = r["weeks"]
    assert prev["is_anchor_week"] is False and latest["is_anchor_week"] is True
    assert prev["alerts_count"] == 0 and prev["alerts"] == []
    assert prev["platforms"]["xiaohongshu"] == {
        "items": 2,
        "engagement_rate_median": 0.16,
        "baseline_median": 0.16,
        "baseline_days": 21,
        "state": "no_baseline",
        "views_median": 1000,
        "views_state": "no_baseline",
    }
    assert latest["alerts_count"] == 3
    assert [(a["metric"], a["scope"]) for a in latest["alerts"]] == [
        ("likes", "platform:xiaohongshu"),
        ("engagement_rate", "platform:xiaohongshu"),
        ("like_rate", "platform:xiaohongshu"),
    ]
    assert latest["alerts"][1]["display"] == "11.0%"
    assert latest["alerts"][1]["band"] == [0.112, 0.208]
    xhs = latest["platforms"]["xiaohongshu"]
    assert xhs["items"] == 1
    assert xhs["engagement_rate_median"] == 0.11
    assert xhs["baseline_median"] == 0.16 and xhs["baseline_days"] == 28
    assert xhs["state"] == "alert"
    assert xhs["views_median"] == 1000 and xhs["views_state"] == "healthy"
    assert latest["quality"]["evidence_coverage"] == 1.0
    assert latest["by_state"]["alert"] == 3
    assert r["platforms"] == ["xiaohongshu"]
    assert r["series"]["weeks"] == [
        {"week_start": "2026-12-07", "week_end": "2026-12-13",
         "is_anchor_week": False, "alerts_count": 0},
        {"week_start": "2026-12-14", "week_end": "2026-12-20",
         "is_anchor_week": True, "alerts_count": 3},
    ]
    p = r["series"]["platforms"][0]
    assert p["platform"] == "xiaohongshu"
    assert [pt["engagement_rate_median"] for pt in p["points"]] == [0.16, 0.11]
    assert [pt["state"] for pt in p["points"]] == ["no_baseline", "alert"]
    assert [pt["alerts_count"] for pt in p["points"]] == [0, 3]
    assert p["latest"] == 0.11 and p["previous"] == 0.16 and p["delta"] == -0.05
    assert p["baseline_median"] == 0.16 and p["baseline_days"] == 28
    assert p["state"] == "alert" and p["alert_weeks"] == 1 and p["alerts_total"] == 3
    assert p["best"] == {"week_start": "2026-12-07", "value": 0.16}
    assert p["worst"] == {"week_start": "2026-12-14", "value": 0.11}
    assert r["counts"] == {
        "weeks": 2,
        "weeks_with_alerts": 1,
        "alerts_total": 3,
        "latest_alerts": 3,
        "previous_alerts": 0,
        "alerts_delta": 3,
    }


def test_trend_series_two_platforms_and_single_week(env):
    db = env["db"]
    for iid in ("p1", "p2", "p3"):
        _exec(db, "INSERT INTO content_items (id, slug, title, status, source_evidence,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
              (iid, iid, iid, "published", json.dumps({"src": "probe"}),
               "2026-11-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"))
    for platform in ("xiaohongshu", "douyin"):
        for iid in ("p1", "p2"):
            _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                      " VALUES (?,?,?,?,?)",
                  (iid, platform, "2026-11-16T08:00:00+08:00", "manual:test",
                   _ok_payload(1000, 100, 20, 30, 10)))
    # 上周：xhs 0.16 / douyin 0.10
    for iid in ("p1", "p2"):
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "xiaohongshu", "2026-12-08T10:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 30, 10)))
        _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
                  " VALUES (?,?,?,?,?)",
              (iid, "douyin", "2026-12-08T11:00:00+08:00", "manual:test", _ok_payload(1000, 60, 20, 15, 5)))
    # 本周：xhs 0.11（告警）/ douyin 0.13（高于基线 0.10）
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "xiaohongshu", "2026-12-15T10:00:00+08:00", "manual:test", _ok_payload(1000, 50, 20, 30, 10)))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("p3", "douyin", "2026-12-15T11:00:00+08:00", "manual:test", _ok_payload(1000, 100, 20, 20, 10)))

    r = metrics.build_trend(weeks=2, anchor="2026-12-16")
    series = {p["platform"]: p for p in r["series"]["platforms"]}
    assert sorted(series) == ["douyin", "xiaohongshu"]
    assert series["douyin"]["latest"] == 0.15 and series["douyin"]["previous"] == 0.10
    assert series["douyin"]["delta"] == 0.05 and series["douyin"]["state"] == "above_baseline"
    assert series["douyin"]["baseline_median"] == 0.10 and series["douyin"]["baseline_days"] == 28
    assert series["douyin"]["alert_weeks"] == 0 and series["douyin"]["alerts_total"] == 0
    assert series["xiaohongshu"]["delta"] == -0.05 and series["xiaohongshu"]["alert_weeks"] == 1
    assert series["xiaohongshu"]["best"] == {"week_start": "2026-12-07", "value": 0.16}
    assert series["xiaohongshu"]["worst"] == {"week_start": "2026-12-14", "value": 0.11}

    one = metrics.build_trend(weeks=1, anchor="2026-12-16")
    xhs_one = one["series"]["platforms"][1]
    assert xhs_one["platform"] == "xiaohongshu"
    assert xhs_one["previous"] is None and xhs_one["delta"] is None
    assert xhs_one["points"][0]["week_start"] == "2026-12-14"


def test_trend_deterministic(env):
    _seed_week(env["db"])
    a = metrics.build_trend(weeks=2, anchor="2026-12-30")
    b = metrics.build_trend(weeks=2, anchor="2026-12-30")
    assert a == b
