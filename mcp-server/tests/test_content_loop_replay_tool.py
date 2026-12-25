"""M9 add-video-loop-replay（卡 1.2）：content_item_timeline 工具层（走 M1/M6/M7 真工具造夹具 + 只读）。"""

import json
import re
import sqlite3
from pathlib import Path

import pytest

from mcp_server.content_loop import reply
from mcp_server.db import database, insert_asset
from mcp_server.tools import content_loop as tools
from mcp_server.tools.publish import publish_record

MCP_DIR = Path(__file__).parent.parent
ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}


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


def _exec(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(sql, args)
        conn.commit()
    finally:
        conn.close()


def _seed_full(db, slug="replay-item"):
    item = tools.content_item_create(title="回放测试", slug=slug)
    item_id = item["id"]
    tools.content_item_update(item_id, status="scripted")
    tools.content_item_update(item_id, status="produced")
    assert tools.review_submit(item_id, True, checks=dict(ALL_TRUE), reviewer="rv")["ok"] is True
    for step in ("confirmed", "publishing", "published"):
        tools.content_item_update(item_id, status=step)
    insert_asset(type="video", slug=slug, stage="rendered")
    publish_record(slug, "xiaohongshu", url="https://www.xiaohongshu.com/explore/replay-1")

    raw = {"comments": [
        {"platform_comment_id": "c1", "text": "怎么买", "author": "甲"},
        {"platform_comment_id": "c2", "text": "好看", "author": "乙"},
    ]}
    assert tools.engagement_collect(item_id, "xiaohongshu", raw)["ok"] is True
    threads = tools.engagement_list(content_item_id=item_id)["threads"]
    t1 = next(t["id"] for t in threads if t["platform_comment_id"] == "c1")
    assert tools.engagement_classify(t1, "consult")["ok"] is True
    assert tools.engagement_draft(t1, "你好")["ok"] is True
    assert tools.metrics_collect(item_id, "xiaohongshu",
                                 {"views": 100, "likes": 5, "comments": 2,
                                  "collects": 1, "shares": 0})["ok"] is True
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at,"
              " created_at) VALUES (?,?,?,?,?,?,?)",
          ("n1", "lesson", item_id, json.dumps({"observation": "标题要短"}), 0.3, None,
           "2026-12-25T09:00:00+00:00"))
    return item_id


def test_timeline_full_chain_and_slug(env):
    item_id = _seed_full(env["db"])
    out = tools.content_item_timeline(item_id)
    assert out["ok"] is True and out["item"]["id"] == item_id
    types = {e["type"] for e in out["events"]}
    assert types == set(replay_types())
    assert out["counts"]["comments"] == 2
    assert out["counts"]["replies"] == 1
    assert out["counts"]["distributions"] == 1
    assert out["counts"]["metrics"] == 1
    assert out["counts"]["notes"] == 1
    assert out["counts"]["events"] == len(out["events"])
    by_slug = tools.content_item_timeline("replay-item")
    assert by_slug["ok"] is True and by_slug["item"]["id"] == item_id


def replay_types():
    from mcp_server.content_loop.replay import EVENT_TYPES
    return EVENT_TYPES


def test_timeline_not_found(env):
    assert tools.content_item_timeline("nope") == {"ok": False, "error": "not_found",
                                                  "item_id_or_slug": "nope"}
    assert tools.content_item_timeline("")["error"] == "not_found"


@pytest.mark.parametrize("bad", [0, 501, "9", True])
def test_timeline_invalid_limit(env, bad):
    assert tools.content_item_timeline("x", limit=bad) == {
        "ok": False, "error": "invalid_limit", "allowed": "1..500"}


def test_timeline_is_read_only(env):
    item_id = _seed_full(env["db"])
    before = _table_counts(env["db"])
    out = tools.content_item_timeline(item_id)
    after = _table_counts(env["db"])
    assert out["ok"] is True
    assert after == before, "content_item_timeline 必须只读"


def test_timeline_registered_on_surface():
    tools_src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    assert "def content_item_timeline(" in tools_src
    assert "content_item_timeline" in main_src
    assert "content_item_timeline" in grp["tools"]
    assert "content_item_timeline" in surface["rules"]["internal_tools"]
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    assert re.search(r"def test_stdio_surface_is_\d+_exact", hosted)
    assert '"content_item_timeline"' in hosted
