"""M1 add-video-content-loop（卡 1.1）：schema 5 张新表 / 索引 / 旧库幂等升级。"""

import sqlite3

from mcp_server.db import database

NEW_TABLES = ("content_items", "comment_threads", "comment_messages",
              "metrics_snapshots", "content_notes")

# 旧版 vaas.db 的最小表结构（只含 assets / distribution，就是当前 database.py 去掉 5 张新表后的样子）
OLD_DDL = """
CREATE TABLE assets (
    id TEXT PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    type TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'draft',
    title TEXT,
    parent_id TEXT,
    lineage_root TEXT,
    provider TEXT,
    file_path TEXT,
    metadata JSON,
    video_id INTEGER,
    owner TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE distribution (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id TEXT NOT NULL,
    video_id INTEGER,
    platform TEXT NOT NULL,
    url TEXT,
    status TEXT DEFAULT 'pending',
    error_message TEXT,
    published_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
"""


def _tables(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    finally:
        conn.close()


def _indexes(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    finally:
        conn.close()


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    finally:
        conn.close()


def _make_old_db(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(OLD_DDL)
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title) VALUES (?,?,?,?,?)",
            ("asset-old", "old-slug", "video", "published", "旧资产"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
            ("asset-old", "xiaohongshu", "https://example.invalid/old", "uploaded"),
        )
        conn.commit()
        assert "content_items" not in {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()


def test_fresh_db_creates_five_new_tables_and_defaults(tmp_path):
    db = tmp_path / "fresh.db"
    database.init_schema(db)

    tables = _tables(db)
    for t in NEW_TABLES:
        assert t in tables, f"缺表 {t}"
    assert {"assets", "distribution", "videos"} <= tables

    cols = _columns(db, "content_items")
    for col in ("id", "slug", "title", "campaign", "status", "source_evidence",
                "script", "storyboard", "review", "variants", "engagement",
                "created_at", "updated_at"):
        assert col in cols, f"content_items 缺列 {col}"

    # status 默认 'idea'
    conn = sqlite3.connect(str(db))
    try:
        conn.execute("INSERT INTO content_items (id, title) VALUES (?,?)", ("x", "t"))
        status = conn.execute(
            "SELECT status FROM content_items WHERE id='x'").fetchone()[0]
        assert status == "idea"
    finally:
        conn.close()

    assert set(_columns(db, "comment_threads")) >= {
        "id", "content_item_id", "platform", "platform_comment_id", "parent_id",
        "author", "text", "category", "sentiment", "first_seen_at", "last_seen_at", "status"}
    assert set(_columns(db, "comment_messages")) >= {
        "id", "thread_id", "direction", "text", "drafted_by", "approved_by", "sent_at", "result"}
    assert set(_columns(db, "metrics_snapshots")) >= {
        "id", "content_item_id", "platform", "fetched_at", "source", "payload"}
    assert set(_columns(db, "content_notes")) >= {
        "id", "kind", "content_item_id", "note", "confidence", "expires_at", "created_at"}


def test_indexes_created(tmp_path):
    db = tmp_path / "idx.db"
    database.init_schema(db)
    idx = _indexes(db)
    for name in ("idx_content_items_status", "idx_content_items_slug",
                 "idx_comment_threads_item", "idx_metrics_item_time"):
        assert name in idx, f"缺索引 {name}"


def test_init_schema_is_idempotent_on_fresh_db(tmp_path):
    db = tmp_path / "twice.db"
    database.init_schema(db)
    database.init_schema(db)
    assert set(NEW_TABLES) <= _tables(db)


def test_old_db_upgrade_keeps_rows_and_is_idempotent(tmp_path):
    db = tmp_path / "old.db"
    _make_old_db(db)

    database.init_schema(db)
    database.init_schema(db)   # 第二次不报错

    assert set(NEW_TABLES) <= _tables(db)

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        assets = conn.execute("SELECT * FROM assets").fetchall()
        dists = conn.execute("SELECT * FROM distribution").fetchall()
    finally:
        conn.close()
    assert len(assets) == 1
    assert assets[0]["id"] == "asset-old" and assets[0]["slug"] == "old-slug"
    assert assets[0]["title"] == "旧资产"
    assert len(dists) == 1
    assert dists[0]["asset_id"] == "asset-old"
    assert dists[0]["platform"] == "xiaohongshu"
    assert dists[0]["url"] == "https://example.invalid/old"
    assert dists[0]["status"] == "uploaded"