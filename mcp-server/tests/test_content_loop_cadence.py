"""M10 add-video-fleet-cadence（模块层）：契约复核 / cron 解析 / 日边界 / 9 槽日 board。"""

import copy
import json
import sqlite3

import pytest

from mcp_server.content_loop import cadence
from mcp_server.content_loop.cadence import (
    FLEET_PACK_ID,
    GATE_ROLES,
    HANDOFF_EDGES,
    KPI_SLOTS,
    MEMBERS,
    MIN_CRON_GAP_MINUTES,
    ROLES_PACK_ID,
    build_cadence_board,
    cron_times,
    normalize_day,
    validate_cadence_contract,
)
from mcp_server.db import database

DAY = "2026-12-26"
IN = "2026-12-26T02:00:00+00:00"          # CST 10:00，命中
IN_CST = "2026-12-26T10:00:00+08:00"       # 同一时刻，+08:00 写法
IN_NAIVE = "2026-12-26 02:00:00"           # SQLite naive（视为 UTC），命中
PREV = "2026-12-25T15:59:00+00:00"         # CST 12-25 23:59，不命中
NEXT = "2026-12-26T16:00:00+00:00"         # CST 12-27 00:00（右开），不命中
OUT = "2020-01-01T00:00:00+00:00"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(path)
    return path


def _exec(path, sql, args=()):
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _contract():
    return {
        "members": copy.deepcopy(list(MEMBERS)),
        "handoff_edges": copy.deepcopy(list(HANDOFF_EDGES)),
        "gate_roles": list(GATE_ROLES),
        "kpi_slots": copy.deepcopy(list(KPI_SLOTS)),
        "pack_ids": {"fleet": FLEET_PACK_ID, "roles": ROLES_PACK_ID},
    }


def _slots(res):
    return {s["key"]: s for s in res["slots"]}


# ── 契约复核 ────────────────────────────────────────────────────────────────


def test_builtin_contract_ok():
    c = validate_cadence_contract()
    assert c["version"] == cadence.CADENCE_VERSION
    assert c["ok"] is True and c["errors"] == []
    assert c["fleet_ref"] == "video-studio-fleet" and c["roles_ref"] == "video-studio-roles"
    assert [m["ref"] for m in c["members"]] == [
        "analyst", "scout", "writer", "producer", "reviewer", "publisher", "engager"]
    assert len(c["members"]) == 7
    assert len(c["kpi_slots"]) == 9
    assert c["gate_roles"] == ["video-reviewer"]
    assert [(e["from"], e["to"]) for e in c["handoff_edges"]] == [
        ("analyst", "scout"), ("scout", "writer"), ("writer", "producer"),
        ("producer", "reviewer"), ("reviewer", "publisher"), ("publisher", "engager")]
    assert len(c["handoff_edges"]) == 6
    assert c["min_cron_gap_minutes"] == 45
    assert c["min_cron_gap_minutes"] >= MIN_CRON_GAP_MINUTES
    assert c["pack_ids"] == {"fleet": FLEET_PACK_ID, "roles": ROLES_PACK_ID}
    by_ref = {m["ref"]: m for m in c["members"]}
    assert by_ref["engager"]["times"] == [780, 1140]
    assert all(m["preset"].startswith("video-") for m in c["members"])
    # 第二参数形式的边（[from, to]）也可复核
    alt = _contract()
    alt["handoff_edges"] = [[e["from"], e["to"]] for e in HANDOFF_EDGES]
    alt["gate_roles"] = tuple(GATE_ROLES)
    assert validate_cadence_contract(alt)["ok"] is True


def test_contract_missing_member():
    c = _contract()
    c["members"] = c["members"][:-1]
    r = validate_cadence_contract(c)
    assert r["ok"] is False
    assert any("members" in e for e in r["errors"])


def test_contract_extra_gate_role():
    c = _contract()
    c["gate_roles"] = ["video-reviewer", "video-publisher"]
    r = validate_cadence_contract(c)
    assert r["ok"] is False
    assert any("gate_roles" in e for e in r["errors"])


def test_contract_cron_gap_too_small():
    c = _contract()
    for m in c["members"]:
        if m["ref"] == "scout":
            m["cron"] = "50 8 * * *"
    r = validate_cadence_contract(c)
    assert r["ok"] is False
    assert r["min_cron_gap_minutes"] == 25
    assert any("cron" in e and "25" in e for e in r["errors"])


def test_contract_missing_kpi_slot():
    c = _contract()
    c["kpi_slots"] = c["kpi_slots"][:-1]
    r = validate_cadence_contract(c)
    assert r["ok"] is False
    assert any("kpi_slots" in e for e in r["errors"])


def test_contract_broken_handoff_edge():
    c = _contract()
    c["handoff_edges"] = c["handoff_edges"][:-1]
    r = validate_cadence_contract(c)
    assert r["ok"] is False
    assert any("handoff_edges" in e for e in r["errors"])


def test_contract_wrong_pack_ids():
    c = _contract()
    c["pack_ids"] = {"fleet": "WRONG", "roles": ROLES_PACK_ID}
    r = validate_cadence_contract(c)
    assert r["ok"] is False
    assert any("pack_ids" in e for e in r["errors"])


def test_contract_bad_preset_and_roles_pack():
    c = _contract()
    c["members"][0]["preset"] = "analyst"
    c["members"][1]["roles_pack"] = "other-pack"
    r = validate_cadence_contract(c)
    assert r["ok"] is False
    assert any("analyst" in e and "preset" in e for e in r["errors"])
    assert any("scout" in e and "roles_pack" in e for e in r["errors"])


# ── cron_times / normalize_day ──────────────────────────────────────────────


def test_cron_times():
    assert cron_times("0 13,19 * * *") == [780, 1140]
    assert cron_times("30 8 * * *") == [510]
    assert cron_times({"cron": "15 9 * * *"}) == [555]
    for bad in ("x 8 * * *", "0 25 * * *", "0 8 * *", "0 8 * * * *", "0,30 8 * * *", "", None, 5):
        with pytest.raises(ValueError) as ei:
            cron_times(bad)
        assert str(ei.value) == "invalid_cron"


def test_normalize_day():
    assert normalize_day(now="2026-12-25T20:00:00+00:00") == "2026-12-26"
    assert normalize_day(day="2026-12-26") == "2026-12-26"
    assert normalize_day(day="2026-12-26", now="2026-01-01T00:00:00Z") == "2026-12-26"
    w = cadence._window_dict("2026-12-26")
    assert w == {"start": "2026-12-25T16:00:00+00:00", "end": "2026-12-26T16:00:00+00:00"}
    for bad in ("2026-13-01", "20261226", "2026-02-30", "bad", 20261226):
        with pytest.raises(ValueError) as ei:
            normalize_day(day=bad)
        assert str(ei.value) == "invalid_day"
    with pytest.raises(ValueError) as ei:
        normalize_day(now="not-a-time")
    assert str(ei.value) == "invalid_now"


# ── board ───────────────────────────────────────────────────────────────────


def test_board_empty_db_all_no_data(db):
    res = build_cadence_board(day=DAY)
    assert res["version"] == cadence.CADENCE_VERSION
    assert res["day"] == DAY
    assert res["window"] == {"start": "2026-12-25T16:00:00+00:00", "end": "2026-12-26T16:00:00+00:00"}
    assert res["gate_roles"] == ["video-reviewer"]
    assert [m["ref"] for m in res["members"]] == [
        "analyst", "scout", "writer", "producer", "reviewer", "publisher", "engager"]
    assert [s["key"] for s in res["slots"]] == [
        "topics_picked", "scripts_done", "clips_rendered", "issues_caught",
        "distributions_done", "replies_sent", "leads_found", "metrics_collected",
        "lessons_distilled"]
    assert len(res["slots"]) == 9
    for s in res["slots"]:
        assert s["status"] == "no_data" and s["value"] is None and s["display"] == "无数据"
    assert res["counts"] == {"slots_total": 9, "ok": 0, "no_data": 9}


def _seed_day(db):
    """按 §1.5 九条规则各插命中行（topics 2 / lessons 2 / 其余 1），并插边界与非命中行。"""
    db = str(db)
    # content_items：i1 三项命中；i2 只命中 topics；i3/i4 边界；i5 审片通过不拦截
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)",
          ("i1", "s1", "t1", "analyzed", json.dumps({"hook": "x"}),
           json.dumps({"passed": False, "issues": [], "reviewed_at": IN}),
           IN_NAIVE, IN))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)",
          ("i2", "s2", "t2", "idea", None, None, IN_CST, OUT))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)",
          ("i3", "s3", "t3", "idea", json.dumps({"a": 1}),
           json.dumps({"passed": False, "reviewed_at": PREV}), PREV, PREV))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)",
          ("i4", "s4", "t4", "idea", None, None, NEXT, NEXT))
    _exec(db, "INSERT INTO content_items (id, slug, title, status, script, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?,?)",
          ("i5", "s5", "t5", "reviewed", None,
           json.dumps({"passed": True, "issues": [], "reviewed_at": IN}), OUT, OUT))
    # assets：a1 命中成片；a2 边界；a3 非 video
    _exec(db, "INSERT INTO assets (id, slug, type, created_at) VALUES (?,?,?,?)",
          ("a1", "clip1", "video", IN_NAIVE))
    _exec(db, "INSERT INTO assets (id, slug, type, created_at) VALUES (?,?,?,?)",
          ("a2", "clip2", "video", PREV))
    _exec(db, "INSERT INTO assets (id, slug, type, created_at) VALUES (?,?,?,?)",
          ("a3", "art1", "article", IN))
    # distribution：d1 命中；d2 边界
    _exec(db, "INSERT INTO distribution (asset_id, platform, status, published_at, created_at) "
              "VALUES (?,?,?,?,?)", ("a1", "xiaohongshu", "published", IN_CST, IN))
    _exec(db, "INSERT INTO distribution (asset_id, platform, status, published_at, created_at) "
              "VALUES (?,?,?,?,?)", ("a1", "douyin", "published", PREV, PREV))
    # comment_threads + comment_messages：m1 命中回复；m2 是 in；m3 边界
    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id, "
              "first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "c1", IN, IN, "replied"))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at) VALUES (?,?,?,?)",
          ("th1", "out", "谢谢", IN_NAIVE))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at) VALUES (?,?,?,?)",
          ("th1", "in", "好棒", IN))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, sent_at) VALUES (?,?,?,?)",
          ("th1", "out", "谢谢", NEXT))
    # reply_log：r1 命中线索；r2 非 escalated；r3 边界；r4 非 record
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at) "
              "VALUES (?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "record", json.dumps({"outcome": "escalated"}), IN))
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at) "
              "VALUES (?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "record", json.dumps({"outcome": "replied"}), IN))
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at) "
              "VALUES (?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "record", json.dumps({"outcome": "escalated"}), PREV))
    _exec(db, "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at) "
              "VALUES (?,?,?,?,?,?)",
          ("th1", "i1", "xiaohongshu", "sent", json.dumps({"outcome": "escalated"}), IN))
    # metrics_snapshots：s1 命中 ok；s2 error 不算；s3 边界
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload) "
              "VALUES (?,?,?,?,?)", ("i1", "xiaohongshu", IN, "manual:test", json.dumps({"status": "ok"})))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload) "
              "VALUES (?,?,?,?,?)", ("i1", "xiaohongshu", IN, "manual:test", json.dumps({"status": "error"})))
    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload) "
              "VALUES (?,?,?,?,?)", ("i1", "xiaohongshu", PREV, "manual:test", json.dumps({"status": "ok"})))
    # content_notes：n1/n2 命中 lesson（两种时区写法）；n3 profile 不算；n4 边界
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n1", "lesson", "i1", json.dumps({"k": 1}), IN))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n2", "lesson", None, json.dumps({"k": 2}), IN_CST))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n3", "profile", "i1", json.dumps({"k": 3}), IN))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, created_at) VALUES (?,?,?,?,?)",
          ("n4", "lesson", "i1", json.dumps({"k": 4}), PREV))


def test_board_seeded_day(db):
    _seed_day(db)
    res = build_cadence_board(day=DAY)
    assert res["day"] == DAY
    assert res["counts"] == {"slots_total": 9, "ok": 9, "no_data": 0}
    slots = _slots(res)
    expected = {
        "topics_picked": 2, "scripts_done": 1, "clips_rendered": 1, "issues_caught": 1,
        "distributions_done": 1, "replies_sent": 1, "leads_found": 1, "metrics_collected": 1,
        "lessons_distilled": 2,
    }
    for key, val in expected.items():
        s = slots[key]
        assert s["status"] == "ok" and s["value"] == val and s["display"] == str(val), key
    assert res["gate_roles"] == ["video-reviewer"]


def test_board_previous_day_does_not_leak(db):
    _seed_day(db)
    res = build_cadence_board(day="2026-12-25")
    slots = _slots(res)
    # 12-25 只命中我们插的边界旧行：i3（topics/script/issue）、a2（clip）、d2、r3、n4
    assert slots["topics_picked"]["value"] == 1
    assert slots["scripts_done"]["value"] == 1     # i3 script 非空 + updated_at=PREV
    assert slots["issues_caught"]["value"] == 1    # i3 review reviewed_at=PREV
    assert slots["clips_rendered"]["value"] == 1
    assert slots["distributions_done"]["value"] == 1
    assert slots["replies_sent"]["value"] == 0     # replies_sent 旧行没有
    assert slots["leads_found"]["value"] == 1
    assert slots["metrics_collected"]["value"] == 1    # s3（PREV, ok）
    assert slots["lessons_distilled"]["value"] == 1
    assert res["counts"] == {"slots_total": 9, "ok": 9, "no_data": 0}


def test_board_partial_tables(db):
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?)", ("x1", "sx", "tx", "idea", IN, IN))
    res = build_cadence_board(day=DAY)
    slots = _slots(res)
    assert slots["topics_picked"]["status"] == "ok" and slots["topics_picked"]["value"] == 1
    assert slots["scripts_done"]["status"] == "ok" and slots["scripts_done"]["value"] == 0
    assert slots["scripts_done"]["display"] == "0"
    assert slots["issues_caught"]["status"] == "ok" and slots["issues_caught"]["value"] == 0
    for key in ("clips_rendered", "distributions_done", "replies_sent", "leads_found",
                "metrics_collected", "lessons_distilled"):
        assert slots[key]["status"] == "no_data" and slots[key]["value"] is None
    assert res["counts"] == {"slots_total": 9, "ok": 3, "no_data": 6}


def test_board_missing_tables_no_error(tmp_path, monkeypatch):
    path = tmp_path / "bare.db"
    monkeypatch.setattr(database, "DB_PATH", path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE content_items (id TEXT PRIMARY KEY, slug TEXT, title TEXT, status TEXT, "
                 "script JSON, review JSON, created_at TEXT, updated_at TEXT)")
    conn.execute("INSERT INTO content_items (id, slug, title, status, created_at, updated_at) "
                 "VALUES (?,?,?,?,?,?)", ("b1", "sb", "tb", "idea", IN, IN))
    conn.commit()
    conn.close()
    res = build_cadence_board(day=DAY)
    assert res["counts"] == {"slots_total": 9, "ok": 3, "no_data": 6}
    assert all(_slots(res)[k]["status"] == "no_data" for k in (
        "clips_rendered", "distributions_done", "replies_sent", "leads_found",
        "metrics_collected", "lessons_distilled"))


def test_board_issues_non_empty_also_counts(db):
    _exec(db, "INSERT INTO content_items (id, slug, title, status, review, created_at, updated_at) "
              "VALUES (?,?,?,?,?,?,?)",
          ("q1", "sq1", "tq", "reviewed",
           json.dumps({"passed": True, "issues": ["字幕错字"], "reviewed_at": IN}), OUT, OUT))
    res = build_cadence_board(day=DAY)
    assert _slots(res)["issues_caught"]["value"] == 1


def test_board_is_read_only(db):
    _seed_day(db)
    conn = sqlite3.connect(str(db))
    before = {}
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        before[name] = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    conn.close()
    build_cadence_board(day=DAY)
    conn = sqlite3.connect(str(db))
    after = {}
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        after[name] = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
    conn.close()
    assert before == after