"""M9 add-video-loop-replay（卡 1.1）：build_timeline 七类事件/排序/截断/脏数据（tmp sqlite，SQL 夹具）。"""

import json
import sqlite3

import pytest

from mcp_server.content_loop import replay
from mcp_server.db import database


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
    database.init_schema(db)
    return {"db": db}


def _seed_full(db):
    review = {
        "version": 1, "passed": True, "issues": [],
        "checks": {"copyright": True, "captions": True, "claims": True, "platform_policy": True},
        "reviewer": "rv", "note": None, "reviewed_at": "2026-12-25T02:00:00+00:00",
    }
    _exec(db, "INSERT INTO content_items (id, slug, title, status, review, created_at, updated_at)"
              " VALUES (?,?,?,?,?,?,?)",
          ("ci-1", "s-1", "回放标题", "published", json.dumps(review),
           "2026-12-25 01:00:00", "2026-12-25 01:00:00"))
    _exec(db, "INSERT INTO assets (id, slug, type, stage) VALUES (?,?,?,?)",
          ("asset-1", "s-1", "video", "published"))
    _exec(db, "INSERT INTO distribution (asset_id, platform, url, status, published_at)"
              " VALUES (?,?,?,?,?)",
          ("asset-1", "xiaohongshu", "https://x/1", "uploaded", "2026-12-25T03:00:00+00:00"))

    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
              " author, text, first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?,?,?)",
          ("t1", "ci-1", "xiaohongshu", "c1", "甲", "怎么买",
           "2026-12-25T04:00:00+00:00", "2026-12-25T04:00:00+00:00", "pending_review"))
    _exec(db, "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
              " author, text, first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?,?,?)",
          ("t2", "ci-1", "xiaohongshu", "c2", "乙", "谢谢",
           "2026-12-25 04:10:00", "2026-12-25 04:10:00", "replied"))

    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by,"
              " sent_at) VALUES (?,?,?,?,?,?)",
          ("t2", "out", "已发回复", "op", "op", "2026-12-25T05:00:00+00:00"))
    _exec(db, "INSERT INTO comment_messages (thread_id, direction, text, drafted_by, approved_by,"
              " sent_at) VALUES (?,?,?,?,?,?)",
          ("t1", "out", "未发草稿", "agent", None, None))

    _exec(db, "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
              " VALUES (?,?,?,?,?)",
          ("ci-1", "xiaohongshu", "2026-12-25T06:00:00+00:00", "manual:test",
           json.dumps({"status": "ok", "metrics": {"views": 100, "likes": 5, "comments": 2,
                                                    "collects": 1, "shares": 0}})))
    _exec(db, "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at,"
              " created_at) VALUES (?,?,?,?,?,?,?)",
          ("n1", "lesson", "ci-1", json.dumps({"observation": "晚上发效果更好"}),
           0.3, None, "2026-12-25T07:00:00+00:00"))


# ─── normalize_limit ──────────────────────────────────────────────────────────


def test_normalize_limit():
    assert replay.normalize_limit(100) == 100
    assert replay.normalize_limit(1) == 1 and replay.normalize_limit(500) == 500
    for bad in (0, 501, -1, "9", True, False, None, 9.0):
        with pytest.raises(ValueError) as exc:
            replay.normalize_limit(bad)
        assert str(exc.value) == "invalid_limit"


# ─── 空链 ─────────────────────────────────────────────────────────────────────


def test_empty_chain_only_created(env):
    _exec(env["db"], "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)",
          ("ci-0", "s-0", "空链", "idea", "2026-12-25 01:00:00", "2026-12-25 01:00:00"))
    out = replay.build_timeline("ci-0")
    assert [e["type"] for e in out["events"]] == ["created"]
    assert out["events"][0]["slug"] == "s-0" and out["events"][0]["title"] == "空链"
    assert out["counts"] == {"events": 1, "comments": 0, "replies": 0, "distributions": 0,
                             "metrics": 0, "notes": 0}
    assert out["truncated"] is False and out["limit"] == 100


# ─── 全链 ─────────────────────────────────────────────────────────────────────


def test_full_chain_order_fields_counts(env):
    _seed_full(env["db"])
    out = replay.build_timeline("ci-1")
    events = out["events"]
    assert [e["type"] for e in events] == [
        "created", "review", "distribution", "comment", "comment", "reply",
        "metrics", "note", "reply",
    ]
    assert events[-1]["sent"] is False
    assert events[-1]["at"] is None
    assert out["counts"] == {"events": 9, "comments": 2, "replies": 2, "distributions": 1,
                             "metrics": 1, "notes": 1}
    assert out["truncated"] is False

    by_type = {}
    for e in events:
        by_type.setdefault(e["type"], []).append(e)
    rv = by_type["review"][0]
    assert rv["passed"] is True and rv["reviewer"] == "rv" and rv["checks"]["captions"] is True
    dist = by_type["distribution"][0]
    assert dist["platform"] == "xiaohongshu" and dist["url"] and dist["status"] == "uploaded"
    met = by_type["metrics"][0]
    assert met["status"] == "ok" and met["metrics"]["views"] == 100
    note = by_type["note"][0]
    assert note["kind"] == "lesson" and note["note"]["observation"]
    sent_reply = [e for e in by_type["reply"] if e["sent"] is True][0]
    assert isinstance(sent_reply["message_id"], int) and sent_reply["approved_by"] == "op"
    # 混合格式排序：SQLite 格式 created（01:00）仍排在 ISO 格式 review（02:00）之前
    assert events[0]["type"] == "created" and events[1]["type"] == "review"


def test_truncate_keeps_full_counts(env):
    _seed_full(env["db"])
    out = replay.build_timeline("ci-1", limit=2)
    assert len(out["events"]) == 2 and out["truncated"] is True
    assert out["counts"]["events"] == 9 and out["limit"] == 2


def test_lookup_by_slug_and_not_found(env):
    _seed_full(env["db"])
    assert replay.build_timeline("s-1")["item"]["id"] == "ci-1"
    with pytest.raises(LookupError):
        replay.build_timeline("nope")


def test_dirty_metrics_payload_does_not_raise(env):
    _exec(env["db"], "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)",
          ("ci-db", "s-db", "脏数据", "idea", "2026-12-25 01:00:00", "2026-12-25 01:00:00"))
    _exec(env["db"], "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source,"
                     " payload) VALUES (?,?,?,?,?)",
          ("ci-db", "xiaohongshu", "2026-12-25T06:00:00+00:00", "manual:test", "not-json"))
    out = replay.build_timeline("ci-db")
    met = [e for e in out["events"] if e["type"] == "metrics"]
    assert len(met) == 1 and met[0]["status"] is None and met[0]["metrics"] is None


def test_bad_note_json_kept_raw(env):
    _exec(env["db"], "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)",
          ("ci-n", "s-n", "坏 note", "idea", "2026-12-25 01:00:00", "2026-12-25 01:00:00"))
    _exec(env["db"], "INSERT INTO content_notes (id, kind, content_item_id, note, confidence,"
                     " expires_at, created_at) VALUES (?,?,?,?,?,?,?)",
          ("n-bad", "lesson", "ci-n", "{oops", 0.1, None, "2026-12-25T07:00:00+00:00"))
    out = replay.build_timeline("ci-n")
    note = [e for e in out["events"] if e["type"] == "note"][0]
    assert note["note"] == "{oops"


def test_item_without_slug_skips_distribution(env):
    _exec(env["db"], "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)",
          ("ci-noslug", None, "无 slug", "idea", "2026-12-25 01:00:00", "2026-12-25 01:00:00"))
    out = replay.build_timeline("ci-noslug")
    assert out["counts"]["distributions"] == 0
    assert [e["type"] for e in out["events"]] == ["created"]