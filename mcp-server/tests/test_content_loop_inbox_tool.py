"""M8 add-video-operator-inbox（卡 1.2）：inbox_list 工具层——空库/非法 limit/只读不写表（tmp sqlite）。"""

import json
import sqlite3
from pathlib import Path

import pytest

from mcp_server.content_loop import reply
from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).parent.parent
BUCKETS = ("review", "confirm", "reply", "escalated")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    monkeypatch.delenv(reply.POLICY_ENV, raising=False)
    database.init_schema(db)
    return {"db": db}


def _table_counts(db):
    conn = sqlite3.connect(str(db))
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    finally:
        conn.close()


def _make_produced(slug):
    item = tools.content_item_create(title="待办测试", slug=slug)
    tools.content_item_update(item["id"], status="scripted")
    tools.content_item_update(item["id"], status="produced")
    return item["id"]


def test_inbox_list_empty_db(env):
    out = tools.inbox_list()
    assert out["ok"] is True
    assert isinstance(out["generated_at"], str) and out["generated_at"]
    assert out["limit"] == 20
    assert out["counts"] == {k: 0 for k in BUCKETS}
    for key in BUCKETS:
        assert out[key] == []


@pytest.mark.parametrize("bad", [0, 101, "20", True])
def test_inbox_list_invalid_limit(env, bad):
    out = tools.inbox_list(bad)
    assert out == {"ok": False, "error": "invalid_limit", "allowed": "1..100"}


def test_inbox_list_is_read_only(env):
    item_id = _make_produced("inbox-ro")
    raw = {"comments": [
        {"platform_comment_id": "c1", "text": "请问怎么买", "author": "甲"},
    ]}
    assert tools.engagement_collect(item_id, "xiaohongshu", raw)["ok"] is True
    tid = tools.engagement_list(content_item_id=item_id)["threads"][0]["id"]
    assert tools.engagement_classify(tid, "consult")["ok"] is True
    draft = tools.engagement_draft(tid, "你好，详情看主页")
    assert draft["ok"] is True

    before = _table_counts(env["db"])
    out = tools.inbox_list()
    after = _table_counts(env["db"])

    assert out["ok"] is True
    assert out["counts"] == {"review": 1, "confirm": 0, "reply": 1, "escalated": 0}
    assert [r["id"] for r in out["review"]] == [item_id]
    assert len(out["reply"]) == 1
    assert out["reply"][0]["thread_id"] == tid
    assert isinstance(out["reply"][0]["message_id"], int)
    assert out["reply"][0]["draft_text"] == "你好，详情看主页"
    assert out["reply"][0]["lead"] is True
    assert after == before, "inbox_list 必须只读：各表行数前后应相等"
    assert after["reply_log"] == before["reply_log"]


def test_inbox_list_registered_on_surface():
    import re
    names = ["inbox_list"]
    tools_src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    for n in names:
        assert f"def {n}(" in tools_src
        assert n in main_src
        assert n in grp["tools"]
        assert n in surface["rules"]["internal_tools"]
    assert "invalid_limit" in tools_src and "generated_at" in tools_src
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    assert re.search(r"def test_stdio_surface_is_\d+_exact", hosted)
    assert '"inbox_list"' in hosted