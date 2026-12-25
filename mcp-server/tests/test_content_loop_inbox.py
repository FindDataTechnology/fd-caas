"""M8 add-video-operator-inbox（卡 1.1）：build_inbox 四组过滤/排序/字段/limit/lead（tmp sqlite，SQL 夹具）。"""

import sqlite3

import pytest

from mcp_server.content_loop import inbox, reply
from mcp_server.db import database


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _exec(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    monkeypatch.delenv(reply.POLICY_ENV, raising=False)
    database.init_schema(db)
    return {"db": db, "tmp": tmp_path}


def _item(db, iid, status, updated_at="2026-12-25T10:00:00+00:00", slug=None):
    _exec(db, "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?)",
          (iid, slug or iid, f"标题 {iid}", status, updated_at, updated_at))


def _thread(db, tid, item_id, status, platform_comment_id=None, category=None,
            last_seen="2026-12-25T10:00:00+00:00", author="甲", text="评论"):
    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
              " author, text, category, sentiment, first_seen_at, last_seen_at, status)"
              " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
          (tid, item_id, "xiaohongshu", platform_comment_id or tid, author, text, category,
           None, last_seen, last_seen, status))


def _msg(db, thread_id, direction="out", text="草稿", drafted_by="agent", sent_at=None):
    conn = sqlite3.connect(str(db))
    try:
        cur = conn.execute(
            "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by,"
            " sent_at) VALUES (?,?,?,?,?,?)",
            (thread_id, direction, text, drafted_by, None, sent_at),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


# ─── normalize_limit ──────────────────────────────────────────────────────────


def test_normalize_limit():
    assert inbox.normalize_limit(20) == 20
    assert inbox.normalize_limit(1) == 1 and inbox.normalize_limit(100) == 100
    for bad in (0, 101, -1, "20", True, False, None, 20.0):
        with pytest.raises(ValueError) as exc:
            inbox.normalize_limit(bad)
        assert str(exc.value) == "invalid_limit"


# ─── 空库 ─────────────────────────────────────────────────────────────────────


def test_build_inbox_empty_db(env):
    out = inbox.build_inbox()
    assert out["counts"] == {"review": 0, "confirm": 0, "reply": 0, "escalated": 0}
    for key in ("review", "confirm", "reply", "escalated"):
        assert out[key] == []


# ─── 四组夹具 ─────────────────────────────────────────────────────────────────


def _seed(env):
    db = env["db"]
    _item(db, "c-prod-old", "produced", "2026-12-25T08:00:00+00:00")
    _item(db, "c-prod-new", "produced", "2026-12-25T09:00:00+00:00")
    _item(db, "c-confirm", "reviewed", "2026-12-25T09:00:00+00:00")
    _item(db, "c-published", "published", "2026-12-25T09:00:00+00:00")

    _thread(db, "t-reply-draft", "c-prod-new", "pending_review", category="consult",
            last_seen="2026-12-25T12:00:00+00:00", author="小王", text="怎么买")
    _thread(db, "t-reply-nodraft", "c-prod-new", "pending_review", category="other",
            last_seen="2026-12-25T11:00:00+00:00", author="小李", text="路过")
    _thread(db, "t-escalated", "c-prod-new", "escalated", category="intent",
            last_seen="2026-12-25T13:00:00+00:00", author="小张", text="想批量采购")
    _thread(db, "t-replied", "c-prod-new", "replied", category="consult")
    _thread(db, "t-new", "c-prod-new", "new")

    m1 = _msg(db, "t-reply-draft", "out", "旧草稿", "agent")
    m2 = _msg(db, "t-reply-draft", "out", "最新草稿", "op")
    _msg(db, "t-reply-draft", "out", "已发草稿", "op", sent_at="2026-12-25T10:30:00+00:00")
    _msg(db, "t-reply-draft", "in", "进来的", None)
    _msg(db, "t-replied", "out", "已发", "op", sent_at="2026-12-25T10:30:00+00:00")
    _msg(db, "t-reply-nodraft", "in", "只有入", None)
    return m1, m2


def test_counts_and_groups(env):
    m1, m2 = _seed(env)
    out = inbox.build_inbox(20)
    assert out["counts"] == {"review": 2, "confirm": 1, "reply": 2, "escalated": 1}

    assert [r["id"] for r in out["review"]] == ["c-prod-new", "c-prod-old"]
    assert out["review"][0]["status"] == "produced" and out["review"][0]["title"]
    assert [r["id"] for r in out["confirm"]] == ["c-confirm"]
    assert all(r["id"] != "c-published" for r in out["review"] + out["confirm"])

    reply_rows = {r["thread_id"]: r for r in out["reply"]}
    assert list(reply_rows) == ["t-reply-draft", "t-reply-nodraft"]  # last_seen_at DESC
    with_draft = reply_rows["t-reply-draft"]
    assert with_draft["message_id"] == m2 and with_draft["draft_text"] == "最新草稿"
    assert with_draft["drafted_by"] == "op"
    assert with_draft["platform"] == "xiaohongshu" and with_draft["author"] == "小王"
    assert with_draft["text"] == "怎么买" and with_draft["category"] == "consult"
    assert with_draft["lead"] is True

    nodraft = reply_rows["t-reply-nodraft"]
    assert nodraft["message_id"] is None and nodraft["draft_text"] is None
    assert nodraft["drafted_by"] is None and nodraft["lead"] is False

    esc = out["escalated"]
    assert [r["thread_id"] for r in esc] == ["t-escalated"]
    assert set(esc[0]) == {"thread_id", "content_item_id", "platform", "author", "text",
                           "category", "sentiment", "last_seen_at"}
    assert esc[0]["category"] == "intent" and esc[0]["author"] == "小张"
    assert "t-replied" not in reply_rows and "t-new" not in reply_rows


def test_limit_truncates_groups_not_counts(env):
    db = env["db"]
    for i in range(3):
        _item(db, f"p{i}", "produced", f"2026-12-25T0{i}:00:00+00:00")
    out = inbox.build_inbox(1)
    assert len(out["review"]) == 1 and out["counts"]["review"] == 3
    assert out["review"][0]["id"] == "p2"


def test_lead_categories_from_policy_and_fallback(env, monkeypatch):
    policy = env["tmp"] / "policy.json"
    policy.write_text('{"lead_categories": ["consult"]}', encoding="utf-8")
    monkeypatch.setenv(reply.POLICY_ENV, str(policy))
    assert inbox.lead_categories() == ["consult"]

    _seed(env)
    out = inbox.build_inbox(20)
    rows = {r["thread_id"]: r for r in out["reply"]}
    assert rows["t-reply-draft"]["lead"] is True  # consult
    _thread(env["db"], "t-intent", "c-prod-new", "pending_review", category="intent",
            last_seen="2026-12-25T09:00:00+00:00")
    rows2 = {r["thread_id"]: r for r in inbox.build_inbox(20)["reply"]}
    assert rows2["t-intent"]["lead"] is False  # intent 不在自定义策略里

    bad = env["tmp"] / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    monkeypatch.setenv(reply.POLICY_ENV, str(bad))
    assert inbox.lead_categories() == ["intent", "consult"]
    assert {r["thread_id"]: r for r in inbox.build_inbox(20)["reply"]}["t-intent"]["lead"] is True