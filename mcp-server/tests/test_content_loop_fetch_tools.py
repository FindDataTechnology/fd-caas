"""M4 add-video-engagement-fetch（卡 1.2）：engagement_fetch / metrics_fetch 工具层（不发网络）。"""

import json
import sqlite3
from pathlib import Path

import pytest

from mcp_server.content_loop import fetchers, store
from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).parent.parent

XHS_COMMENTS = {
    "data": {
        "comments": [
            {"id": "c1", "content": "好看", "create_time": 1735000000,
             "user_info": {"nickname": "甲"},
             "sub_comments": [{"id": "c1r1", "content": "同感", "create_time": 1735000100,
                               "user_info": {"nickname": "乙"}}]},
            {"id": "c2", "content": "怎么买", "create_time": 1735000200,
             "user_info": {"nickname": "丙"}},
        ]
    }
}
XHS_METRICS = {"data": {"view_count": 1000, "liked_count": 100, "comment_count": 20,
                        "collected_count": 30, "share_count": 10}}


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    item = store.create_item("抓取测试", slug="fetch-item")
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
        ("asset-fetch", "fetch-item", "video", "rendered"),
    )
    conn.execute(
        "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
        ("asset-fetch", "xiaohongshu", "https://www.xiaohongshu.com/explore/fetch-1", "uploaded"),
    )
    conn.commit()
    conn.close()

    cookie_dir = tmp_path / "cookies"
    (cookie_dir / "xiaohongshu_uploader").mkdir(parents=True)
    (cookie_dir / "xiaohongshu_uploader" / "account.json").write_text(
        json.dumps({"cookies": [{"name": "web_session", "value": "x", "domain": ".xiaohongshu.com"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("VAAS_COOKIE_DIR", str(cookie_dir))
    monkeypatch.setenv("VAAS_PLATFORM_FETCH", "1")
    yield {"db": db, "item_id": item["id"], "cookie_dir": cookie_dir}
    fetchers.set_transport(None)
    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)


def test_fetch_disabled_by_default(env, monkeypatch):
    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
    out = tools.engagement_fetch(env["item_id"], "xiaohongshu")
    assert out["ok"] is False and out["error"] == "fetch_disabled"
    assert _rows(env["db"], "SELECT COUNT(*) c FROM comment_threads")[0]["c"] == 0


def test_not_found_and_missing_post_url(env, monkeypatch):
    out = tools.engagement_fetch("nope", "xiaohongshu")
    assert out["ok"] is False and out["error"] == "not_found"
    # item 无分发记录 → missing_post_url
    bare = store.create_item("无分发", slug="bare-item")
    out = tools.engagement_fetch(bare["id"], "xiaohongshu")
    assert out["ok"] is False and out["error"] == "missing_post_url"
    out = tools.metrics_fetch(bare["id"], "xiaohongshu")
    assert out["ok"] is False and out["error"] == "missing_post_url"


def test_engagement_fetch_inserts_and_is_idempotent(env):
    calls = []

    def fake(url, **kw):
        calls.append({"url": url, **kw})
        return XHS_COMMENTS

    fetchers.set_transport(fake)
    out = tools.engagement_fetch(env["item_id"], "xiaohongshu")
    assert out["ok"] is True, out
    assert out["inserted"] == 3 and out["seen"] == 3
    assert calls[0]["url"] == "https://www.xiaohongshu.com/explore/fetch-1"
    assert calls[0]["kind"] == "comments"
    assert calls[0]["limit"] == 20

    rows = _rows(env["db"], "SELECT * FROM comment_threads ORDER BY rowid")
    assert len(rows) == 3
    by_cid = {r["platform_comment_id"]: r for r in rows}
    assert by_cid["c1r1"]["parent_id"] == "c1"
    assert by_cid["c1"]["parent_id"] is None

    again = tools.engagement_fetch(env["item_id"], "xiaohongshu")
    assert again["ok"] is True and again["inserted"] == 0 and again["updated"] == 3
    assert _rows(env["db"], "SELECT COUNT(*) c FROM comment_threads")[0]["c"] == 3


def test_engagement_fetch_matches_direct_collect(env, tmp_path, monkeypatch):
    fetchers.set_transport(lambda url, **kw: XHS_COMMENTS)
    tools.engagement_fetch(env["item_id"], "xiaohongshu")
    direct = _rows(env["db"], "SELECT platform_comment_id, parent_id, author, text FROM comment_threads"
                             " ORDER BY platform_comment_id")
    # 另起一个库直接 engagement_collect 同 raw 对比
    db2 = tmp_path / "vaas2.db"
    monkeypatch.setattr(database, "DB_PATH", db2)
    database.init_schema(db2)
    item2 = store.create_item("对照", slug="fetch-item-2")
    out = tools.engagement_collect(item2["id"], "xiaohongshu", XHS_COMMENTS)
    assert out["ok"] is True
    got = _rows(db2, "SELECT platform_comment_id, parent_id, author, text FROM comment_threads"
                     " ORDER BY platform_comment_id")
    assert got == direct


def test_metrics_fetch_and_disabled(env, monkeypatch):
    fetchers.set_transport(lambda url, **kw: XHS_METRICS)
    out = tools.metrics_fetch(env["item_id"], "xiaohongshu")
    assert out["ok"] is True, out
    assert out["status"] == "ok"
    assert out["metrics"] == {"views": 1000, "likes": 100, "comments": 20, "collects": 30, "shares": 10}

    q = tools.metrics_query(content_item_id=env["item_id"])
    assert q["count"] == 1
    snap = q["snapshots"][0]
    assert snap["source"] == "fetch:xiaohongshu"
    assert snap["status"] == "ok"
    assert snap["metrics"]["views"] == 1000

    monkeypatch.delenv("VAAS_PLATFORM_FETCH", raising=False)
    out2 = tools.metrics_fetch(env["item_id"], "xiaohongshu")
    assert out2["ok"] is False and out2["error"] == "fetch_disabled"
    assert tools.metrics_query(content_item_id=env["item_id"])["count"] == 1


def test_fetch_registration():
    src = (MCP_DIR / "mcp_server" / "tools" / "content_loop.py").read_text(encoding="utf-8")
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    cl_tools = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")["tools"]
    for name in ("engagement_fetch", "metrics_fetch"):
        assert f"def {name}(" in src
        assert name in main_src
        assert name in cl_tools