"""M6 add-video-reply-gate（卡 1.2）：engagement_classify/draft/reply/record 工具层（不发网络）。"""

import json
import sqlite3
from pathlib import Path

import pytest

from mcp_server.content_loop import reply, reply_send, store
from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).parent.parent

BASE_POLICY = {
    "always_review": True,
    "auto_ok_categories": [],
    "never_reply_categories": ["spam", "negative"],
    "lead_categories": ["consult", "intent"],
    "rate_limit": {"per_hour": 10},
    "quiet_hours": None,
}


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _write_policy(tmp_path, **overrides):
    policy = {**BASE_POLICY, **overrides}
    f = tmp_path / "policy.json"
    f.write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    return f


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    policy_file = _write_policy(tmp_path)
    monkeypatch.setenv(reply.POLICY_ENV, str(policy_file))

    # 内容 + 资产 + 分发（xiaohongshu url）
    item = store.create_item("回复测试", slug="reply-item")
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
                 ("asset-reply", "reply-item", "video", "published"))
    conn.execute("INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
                 ("asset-reply", "xiaohongshu", "https://www.xiaohongshu.com/explore/reply-1", "uploaded"))
    conn.commit()
    conn.close()

    raw = {"comments": [
        {"platform_comment_id": "c1", "text": "请问这个怎么买", "author": "甲"},
        {"platform_comment_id": "c2", "text": "加V信看主页", "author": "乙"},
    ]}
    assert tools.engagement_collect(item["id"], "xiaohongshu", raw)["ok"] is True
    threads = {t["platform_comment_id"]: t for t in
               tools.engagement_list(content_item_id=item["id"], limit=50)["threads"]}
    t1, t2 = threads["c1"]["id"], threads["c2"]["id"]
    assert tools.engagement_classify(t1, "consult")["ok"] is True
    assert tools.engagement_classify(t2, "spam")["ok"] is True

    calls = []

    def fake_transport(platform, post_url, platform_comment_id, text, *, timeout=30):
        calls.append({"platform": platform, "post_url": post_url,
                      "platform_comment_id": platform_comment_id, "text": text,
                      "timeout": timeout})
        return {"platform_reply_id": "pr-1", "echo": text}

    reply.set_transport(fake_transport)
    yield {"db": db, "item_id": item["id"], "t1": t1, "t2": t2, "calls": calls,
           "policy_file": policy_file, "tmp": tmp_path}
    reply.set_transport(None)


# ─── classify ─────────────────────────────────────────────────────────────────


def test_classify_invalid_and_not_found(env):
    bad = tools.engagement_classify(env["t1"], "bogus")
    assert bad["ok"] is False and bad["error"] == "invalid_category"
    assert bad["allowed"] == list(reply.CATEGORIES)
    missing = tools.engagement_classify("nope", "consult")
    assert missing == {"ok": False, "error": "not_found", "thread_id": "nope"}


def test_classify_success_filters_in_list(env):
    out = tools.engagement_classify(env["t1"], "consult", sentiment="positive")
    assert out == {"ok": True, "thread_id": env["t1"], "category": "consult",
                   "sentiment": "positive"}
    listed = tools.engagement_list(category="consult")
    assert [t["id"] for t in listed["threads"]] == [env["t1"]]


# ─── draft ────────────────────────────────────────────────────────────────────


def test_draft_consult_queued_for_review(env):
    out = tools.engagement_draft(env["t1"], "你好，感谢咨询～可以看主页链接")
    assert out["ok"] is True and out["action"] == "queued_for_review"
    assert out["status"] == "pending_review" and out["lead"] is True
    assert isinstance(out["message_id"], int) and out["category"] == "consult"
    listed = tools.engagement_list(status="pending_review")
    assert [t["id"] for t in listed["threads"]] == [env["t1"]]
    rows = _rows(env["db"], "SELECT * FROM comment_messages WHERE thread_id=?", (env["t1"],))
    assert len(rows) == 1 and rows[0]["direction"] == "out"
    assert rows[0]["sent_at"] is None and rows[0]["approved_by"] is None
    assert env["calls"] == []  # 草稿绝不发


def test_draft_spam_never_reply_no_out_message(env):
    out = tools.engagement_draft(env["t2"], "感谢关注")
    assert out == {"ok": True, "action": "never_reply", "thread_id": env["t2"],
                   "status": "never_reply", "message_id": None}
    assert _rows(env["db"], "SELECT * FROM comment_messages WHERE thread_id=?", (env["t2"],)) == []
    threads = tools.engagement_list(status="never_reply")["threads"]
    assert [t["id"] for t in threads] == [env["t2"]]


def test_draft_empty_text_and_missing(env):
    assert tools.engagement_draft(env["t1"], "   ") == {"ok": False, "error": "empty_text"}
    assert tools.engagement_draft("nope", "hi")["error"] == "not_found"


def test_draft_invalid_policy_returns_error(env, monkeypatch):
    bad = env["tmp"] / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    monkeypatch.setenv(reply.POLICY_ENV, str(bad))
    out = tools.engagement_draft(env["t1"], "hi")
    assert out["ok"] is False and out["error"] == "invalid_policy"


# ─── reply ────────────────────────────────────────────────────────────────────


def test_reply_requires_approval_and_sends_nothing(env):
    draft = tools.engagement_draft(env["t1"], "回复正文")
    out = tools.engagement_reply(env["t1"], message_id=draft["message_id"])
    assert out["ok"] is False and out["error"] == "needs_approval"
    assert out["message_id"] == draft["message_id"]
    assert env["calls"] == []
    rows = _rows(env["db"], "SELECT sent_at FROM comment_messages WHERE id=?", (draft["message_id"],))
    assert rows[0]["sent_at"] is None
    audits = _rows(env["db"], "SELECT action FROM reply_log ORDER BY id")
    assert "blocked_review" in [a["action"] for a in audits]


def test_reply_never_reply_thread(env):
    out = tools.engagement_reply(env["t2"])
    assert out["ok"] is False and out["error"] == "never_reply"
    assert env["calls"] == []


def test_reply_approved_success(env):
    draft = tools.engagement_draft(env["t1"], "回复正文")
    out = tools.engagement_reply(env["t1"], message_id=draft["message_id"], approved_by="op")
    assert out["ok"] is True and out["sent"] is True
    assert out["thread_status"] == "replied" and out["platform_reply_id"] == "pr-1"
    assert out["message_id"] == draft["message_id"]
    assert len(env["calls"]) == 1
    call = env["calls"][0]
    assert call["platform"] == "xiaohongshu"
    assert call["post_url"] == "https://www.xiaohongshu.com/explore/reply-1"
    assert call["platform_comment_id"] == "c1"
    assert call["text"] == "回复正文"
    msg = _rows(env["db"], "SELECT * FROM comment_messages WHERE id=?", (draft["message_id"],))[0]
    assert msg["sent_at"] is not None and msg["approved_by"] == "op"
    assert json.loads(msg["result"])["platform_reply_id"] == "pr-1"
    thread = _rows(env["db"], "SELECT status FROM comment_threads WHERE id=?", (env["t1"],))[0]
    assert thread["status"] == "replied"
    actions = [r["action"] for r in _rows(env["db"], "SELECT action FROM reply_log ORDER BY id")]
    assert "sent" in actions


def test_reply_no_draft_and_unknown_thread(env):
    out = tools.engagement_reply(env["t1"])
    assert out == {"ok": False, "error": "no_draft", "thread_id": env["t1"]}
    assert tools.engagement_reply("nope")["error"] == "not_found"


def test_reply_missing_post_url(env):
    item2 = store.create_item("无分发", slug="no-dist")
    raw = {"comments": [{"platform_comment_id": "c9", "text": "怎么买"}]}
    assert tools.engagement_collect(item2["id"], "xiaohongshu", raw)["ok"] is True
    tid = tools.engagement_list(content_item_id=item2["id"])["threads"][0]["id"]
    tools.engagement_classify(tid, "consult")
    draft = tools.engagement_draft(tid, "回复正文")
    out = tools.engagement_reply(tid, message_id=draft["message_id"], approved_by="op")
    assert out["ok"] is False and out["error"] == "missing_post_url"
    assert env["calls"] == []


def test_reply_rate_limit_blocks_without_side_effects(env, monkeypatch):
    _write_policy(env["tmp"], rate_limit={"per_hour": 1})
    now = "2026-12-25T12:00:00+00:00"
    d1 = tools.engagement_draft(env["t1"], "第一条")
    ok = tools.engagement_reply(env["t1"], message_id=d1["message_id"], approved_by="op", now=now)
    assert ok["ok"] is True and ok["sent"] is True
    assert len(env["calls"]) == 1

    # 另建线程 + 草稿
    raw = {"comments": [{"platform_comment_id": "c3", "text": "第二个咨询"}]}
    tools.engagement_collect(env["item_id"], "xiaohongshu", raw)
    t3 = next(t["id"] for t in tools.engagement_list(content_item_id=env["item_id"])["threads"]
              if t["platform_comment_id"] == "c3")
    tools.engagement_classify(t3, "intent")
    d2 = tools.engagement_draft(t3, "第二条")

    out = tools.engagement_reply(t3, message_id=d2["message_id"], approved_by="op", now=now)
    assert out["ok"] is False and out["error"] == "rate_limit"
    assert out["reason"] == "rate_limit" and out["limit"] == 1 and out["sent_last_hour"] == 1
    assert len(env["calls"]) == 1  # 不发请求
    msg = _rows(env["db"], "SELECT sent_at FROM comment_messages WHERE id=?", (d2["message_id"],))[0]
    assert msg["sent_at"] is None
    thread = _rows(env["db"], "SELECT status FROM comment_threads WHERE id=?", (t3,))[0]
    assert thread["status"] == "pending_review"
    rl = _rows(env["db"], "SELECT detail FROM reply_log WHERE action='rate_limited'")
    assert len(rl) == 1 and json.loads(rl[0]["detail"])["reason"] == "rate_limit"


def test_reply_transport_failure_is_structured(env):
    def boom(platform, post_url, platform_comment_id, text, *, timeout=30):
        raise RuntimeError("boom")

    reply.set_transport(boom)
    draft = tools.engagement_draft(env["t1"], "回复正文")
    out = tools.engagement_reply(env["t1"], message_id=draft["message_id"], approved_by="op")
    assert out["ok"] is False and out["error"] == "reply_failed" and "boom" in out["message"]
    assert _rows(env["db"], "SELECT * FROM reply_log WHERE action='failed'")
    msg = _rows(env["db"], "SELECT sent_at FROM comment_messages WHERE id=?", (draft["message_id"],))[0]
    assert msg["sent_at"] is None
    thread = _rows(env["db"], "SELECT status FROM comment_threads WHERE id=?", (env["t1"],))[0]
    assert thread["status"] == "pending_review"


def test_reply_quiet_hours(env, monkeypatch):
    _write_policy(env["tmp"], quiet_hours={"start": "23:00", "end": "08:00"})
    draft = tools.engagement_draft(env["t1"], "回复正文")
    out = tools.engagement_reply(env["t1"], message_id=draft["message_id"], approved_by="op",
                                 now="2026-12-25T23:30:00+08:00")
    assert out["ok"] is False and out["error"] == "quiet_hours"
    assert env["calls"] == []
    assert _rows(env["db"], "SELECT * FROM reply_log WHERE action='quiet_hours'")


def test_reply_auto_ok_policy_skips_approval(env, monkeypatch):
    _write_policy(env["tmp"], always_review=False, auto_ok_categories=["consult"])
    draft = tools.engagement_draft(env["t1"], "自动回复")
    out = tools.engagement_reply(env["t1"], message_id=draft["message_id"])
    assert out["ok"] is True and out["sent"] is True
    msg = _rows(env["db"], "SELECT approved_by FROM comment_messages WHERE id=?", (draft["message_id"],))[0]
    assert msg["approved_by"] == "policy:auto"


def test_reply_default_transport_login_required(env, monkeypatch, tmp_path):
    reply.set_transport(None)
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(tmp_path / "empty-cookies"))
    draft = tools.engagement_draft(env["t1"], "回复正文")
    out = tools.engagement_reply(env["t1"], message_id=draft["message_id"], approved_by="op")
    assert out["ok"] is False and out["error"] == "login_required"
    assert out["platform"] == "xiaohongshu" and "account_file" in out
    assert _rows(env["db"], "SELECT * FROM reply_log WHERE action='login_required'")


def test_reply_default_transport_goes_through_reply_send(env, monkeypatch, tmp_path):
    """add-video-reply-send：默认 transport 不再 reply_transport_unavailable，走 reply_send 真实发送。"""
    reply.set_transport(None)
    cookies = tmp_path / "cookies"
    (cookies / "xiaohongshu_uploader").mkdir(parents=True)
    (cookies / "xiaohongshu_uploader" / "account.json").write_text(
        json.dumps({"cookies": [{"name": "web_session", "value": "v1",
                                 "domain": ".xiaohongshu.com", "path": "/"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(cookies))
    driver_calls = []

    def fake_driver(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        driver_calls.append({"platform": platform, "post_url": post_url,
                             "platform_comment_id": platform_comment_id, "text": text,
                             "cookies": cookies, "timeout": timeout})
        return {"platform_reply_id": "pr-default", "via": "fake-driver"}

    reply_send.set_driver(fake_driver)
    try:
        draft = tools.engagement_draft(env["t1"], "已经私信你啦")
        out = tools.engagement_reply(env["t1"], message_id=draft["message_id"],
                                     approved_by="op")
        assert out["ok"] is True and out["sent"] is True
        assert out["platform_reply_id"] == "pr-default"
        assert out["thread_status"] == "replied"
        assert driver_calls == [{
            "platform": "xiaohongshu",
            "post_url": "https://www.xiaohongshu.com/explore/reply-1",
            "platform_comment_id": "c1",
            "text": "已经私信你啦",
            "cookies": [{"name": "web_session", "value": "v1",
                         "domain": ".xiaohongshu.com", "path": "/"}],
            "timeout": 30,
        }]
        msg = _rows(env["db"], "SELECT sent_at, approved_by FROM comment_messages WHERE id=?",
                    (draft["message_id"],))[0]
        assert msg["sent_at"] and msg["approved_by"] == "op"
        thread = _rows(env["db"], "SELECT status FROM comment_threads WHERE id=?", (env["t1"],))[0]
        assert thread["status"] == "replied"
        assert _rows(env["db"], "SELECT * FROM reply_log WHERE action='sent'")
        assert not _rows(env["db"],
                         "SELECT * FROM reply_log WHERE detail LIKE '%reply_transport_unavailable%'")
    finally:
        reply_send.set_driver(None)


def test_reply_default_transport_reply_send_error_is_structured(env, monkeypatch, tmp_path):
    """driver 报 comment_not_found → 结构化失败 + failed 审计 + 线程/草稿不动。"""
    from mcp_server.content_loop.reply_send import ReplySendError

    reply.set_transport(None)
    cookies = tmp_path / "cookies"
    (cookies / "xiaohongshu_uploader").mkdir(parents=True)
    (cookies / "xiaohongshu_uploader" / "account.json").write_text(
        json.dumps({"cookies": [{"name": "web_session", "value": "v1"}]}), encoding="utf-8",
    )
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(cookies))

    def not_found(platform, post_url, platform_comment_id, text, *, cookies, timeout=30):
        raise ReplySendError("comment_not_found", "页面里找不到目标评论")

    reply_send.set_driver(not_found)
    try:
        draft = tools.engagement_draft(env["t1"], "回复正文")
        out = tools.engagement_reply(env["t1"], message_id=draft["message_id"],
                                     approved_by="op")
        assert out["ok"] is False and out["error"] == "comment_not_found"
        msg = _rows(env["db"], "SELECT sent_at FROM comment_messages WHERE id=?",
                    (draft["message_id"],))[0]
        assert msg["sent_at"] is None
        thread = _rows(env["db"], "SELECT status FROM comment_threads WHERE id=?", (env["t1"],))[0]
        assert thread["status"] == "pending_review"
        failed = _rows(env["db"], "SELECT * FROM reply_log WHERE action='failed'")
        assert failed and "comment_not_found" in failed[-1]["detail"]
    finally:
        reply_send.set_driver(None)


# ─── record ───────────────────────────────────────────────────────────────────


def test_record_escalated_updates_item_engagement(env):
    out = tools.engagement_record(env["t1"], "escalated", note="转人工")
    assert out == {"ok": True, "thread_id": env["t1"], "status": "escalated"}
    item = tools.content_item_get(env["item_id"])
    assert item["engagement"]["last_outcome"] == "escalated"
    assert item["engagement"]["note"] == "转人工"
    assert item["engagement"]["outcome_at"]
    thread = _rows(env["db"], "SELECT status FROM comment_threads WHERE id=?", (env["t1"],))[0]
    assert thread["status"] == "escalated"


def test_record_invalid_outcome_and_missing_thread(env):
    bad = tools.engagement_record(env["t1"], "bogus")
    assert bad["ok"] is False and bad["error"] == "invalid_outcome"
    assert bad["allowed"] == list(reply.OUTCOMES)
    assert tools.engagement_record("nope", "ignored")["error"] == "not_found"


# ─── 注册面 ───────────────────────────────────────────────────────────────────


def test_four_tools_registered_on_surface():
    names = ["engagement_classify", "engagement_draft", "engagement_reply", "engagement_record"]
    tools_src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    for n in names:
        assert f"def {n}(" in tools_src
        assert n in main_src
        assert n in grp["tools"]
        assert n in surface["rules"]["internal_tools"]
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    import re as _re
    assert _re.search(r"def test_stdio_surface_is_\d+_exact", hosted)
