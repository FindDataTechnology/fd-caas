"""M6 add-video-reply-gate（卡 1.1）：回复闸纯策略层（策略/分类/时间/静音时段/审计计数/DDL）。"""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from mcp_server.content_loop import reply
from mcp_server.content_loop.reply import ReplyError
from mcp_server.db import database


# ─── load_policy ──────────────────────────────────────────────────────────────


def test_load_policy_defaults_without_env_or_file(tmp_path, monkeypatch):
    monkeypatch.delenv(reply.POLICY_ENV, raising=False)
    monkeypatch.setattr(reply, "default_policy_path", lambda: tmp_path / "missing.json")
    policy = reply.load_policy()
    assert policy == reply.DEFAULT_POLICY
    assert policy is not reply.DEFAULT_POLICY
    assert policy["rate_limit"] is not reply.DEFAULT_POLICY["rate_limit"]


def test_load_policy_env_partial_merges_defaults(tmp_path, monkeypatch):
    f = tmp_path / "policy.json"
    f.write_text('{"rate_limit": {"per_hour": 3}}', encoding="utf-8")
    monkeypatch.setenv(reply.POLICY_ENV, str(f))
    policy = reply.load_policy()
    assert policy["rate_limit"] == {"per_hour": 3}
    assert policy["always_review"] is True
    assert policy["auto_ok_categories"] == []
    assert policy["never_reply_categories"] == ["spam", "negative"]
    assert policy["quiet_hours"] is None


def test_load_policy_explicit_path_wins_over_env(tmp_path, monkeypatch):
    env_f = tmp_path / "env.json"
    env_f.write_text('{"rate_limit": {"per_hour": 3}}', encoding="utf-8")
    explicit = tmp_path / "explicit.json"
    explicit.write_text('{"rate_limit": {"per_hour": 7}}', encoding="utf-8")
    monkeypatch.setenv(reply.POLICY_ENV, str(env_f))
    assert reply.load_policy(explicit)["rate_limit"]["per_hour"] == 7


def test_load_policy_invalid_json_raises(tmp_path, monkeypatch):
    f = tmp_path / "bad.json"
    f.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv(reply.POLICY_ENV, str(f))
    with pytest.raises(ReplyError) as exc:
        reply.load_policy()
    assert exc.value.code == "invalid_policy"


def test_load_policy_non_dict_raises(tmp_path, monkeypatch):
    f = tmp_path / "list.json"
    f.write_text("[1, 2]", encoding="utf-8")
    monkeypatch.setenv(reply.POLICY_ENV, str(f))
    with pytest.raises(ReplyError) as exc:
        reply.load_policy()
    assert exc.value.code == "invalid_policy"


# ─── category_action ──────────────────────────────────────────────────────────


def test_category_action_default_policy():
    p = reply.DEFAULT_POLICY
    assert reply.category_action(p, "consult") == "review"
    assert reply.category_action(p, "intent") == "review"
    assert reply.category_action(p, "spam") == "never_reply"
    assert reply.category_action(p, "negative") == "never_reply"
    assert reply.category_action(p, None) == "review"


def test_category_action_auto_ok_requires_always_review_false():
    p = {**reply.DEFAULT_POLICY, "always_review": False, "auto_ok_categories": ["consult"]}
    assert reply.category_action(p, "consult") == "auto_ok"
    assert reply.category_action(p, "intent") == "review"
    p_review = {**p, "always_review": True}
    assert reply.category_action(p_review, "consult") == "review"


def test_category_action_never_reply_beats_auto_ok():
    p = {**reply.DEFAULT_POLICY, "always_review": False,
         "auto_ok_categories": ["spam", "consult"]}
    assert reply.category_action(p, "spam") == "never_reply"
    assert reply.category_action(p, "consult") == "auto_ok"


# ─── parse_now / utc_iso ──────────────────────────────────────────────────────


def test_parse_now_none_returns_aware_utc():
    now = reply.parse_now(None)
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


def test_parse_now_offsets_and_z_and_naive():
    dt = reply.parse_now("2026-12-25T12:00:00+08:00")
    assert reply.utc_iso(dt) == "2026-12-25T04:00:00+00:00"
    z = reply.parse_now("2026-12-25T12:00:00Z")
    assert reply.utc_iso(z) == "2026-12-25T12:00:00+00:00"
    naive = reply.parse_now("2026-12-25T12:00:00")
    assert naive.tzinfo == timezone.utc
    assert reply.parse_now(datetime(2026, 12, 25, 12, 0)).tzinfo == timezone.utc


def test_parse_now_invalid_raises():
    with pytest.raises(ReplyError) as exc:
        reply.parse_now("not-a-time")
    assert exc.value.code == "invalid_now"
    with pytest.raises(ReplyError) as exc2:
        reply.parse_now(12345)
    assert exc2.value.code == "invalid_now"


# ─── in_quiet_hours ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("hm,expected", [("23:30", True), ("07:59", True), ("08:00", False),
                                         ("12:00", False), ("23:00", True)])
def test_quiet_hours_cross_midnight(hm, expected):
    policy = {"quiet_hours": {"start": "23:00", "end": "08:00"}}
    dt = datetime.fromisoformat(f"2026-12-25T{hm}:00+00:00")
    assert reply.in_quiet_hours(policy, dt) is expected


@pytest.mark.parametrize("hm,expected", [("09:00", True), ("17:59", True), ("18:00", False),
                                         ("08:59", False)])
def test_quiet_hours_same_day(hm, expected):
    policy = {"quiet_hours": {"start": "09:00", "end": "18:00"}}
    dt = datetime.fromisoformat(f"2026-12-25T{hm}:00+00:00")
    assert reply.in_quiet_hours(policy, dt) is expected


def test_quiet_hours_none_is_false():
    dt = datetime(2026, 12, 25, 23, 30, tzinfo=timezone.utc)
    assert reply.in_quiet_hours({"quiet_hours": None}, dt) is False
    assert reply.in_quiet_hours({}, dt) is False


def test_quiet_hours_invalid_format_raises():
    dt = datetime(2026, 12, 25, 23, 30, tzinfo=timezone.utc)
    for bad in ({"start": "25:00", "end": "08:00"}, {"start": "9:00", "end": "18:00"},
                {"start": "23:00"}, "23:00-08:00"):
        with pytest.raises(ReplyError) as exc:
            reply.in_quiet_hours({"quiet_hours": bad}, dt)
        assert exc.value.code == "invalid_policy"


def test_quiet_hours_uses_dt_own_timezone():
    policy = {"quiet_hours": {"start": "23:00", "end": "08:00"}}
    # 15:30 UTC == 23:30 +08:00 → 静音
    dt = datetime.fromisoformat("2026-12-25T23:30:00+08:00")
    assert reply.in_quiet_hours(policy, dt) is True


# ─── DDL / count_sent_last_hour ───────────────────────────────────────────────


def test_init_schema_idempotent_with_reply_log(tmp_path):
    db = tmp_path / "vaas.db"
    database.init_schema(db)
    database.init_schema(db)
    conn = sqlite3.connect(str(db))
    try:
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','index')")}
    finally:
        conn.close()
    assert "reply_log" in names
    assert "idx_reply_log_time" in names
    assert "idx_reply_log_thread" in names


def test_count_sent_last_hour(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    ts = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    conn = database.get_connection()
    try:
        reply.write_audit(conn, thread={"id": "t1"}, action="sent", ts=ts)
        reply.write_audit(conn, thread={"id": "t1"}, action="sent", ts=ts - timedelta(hours=2))
        reply.write_audit(conn, thread={"id": "t1"}, action="rate_limited", ts=ts)
        assert reply.count_sent_last_hour(conn, ts) == 1
    finally:
        conn.close()


def test_write_audit_stores_thread_fields_and_detail(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    ts = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    conn = database.get_connection()
    try:
        rid = reply.write_audit(
            conn, thread={"id": "t1", "content_item_id": "i1", "platform": "xiaohongshu"},
            action="drafted", detail={"message_id": 5, "中文": "а"}, ts=ts,
        )
        row = conn.execute("SELECT * FROM reply_log WHERE id = ?", (rid,)).fetchone()
        assert row["thread_id"] == "t1"
        assert row["content_item_id"] == "i1"
        assert row["platform"] == "xiaohongshu"
        assert row["action"] == "drafted"
        assert row["created_at"] == "2026-12-25T12:00:00+00:00"
        assert "message_id" in row["detail"] and "中文" in row["detail"]
    finally:
        conn.close()