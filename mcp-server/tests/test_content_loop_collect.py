"""M1 add-video-content-loop（卡 1.4）：评论/指标幂等落库与查询（collect）。"""

import json
import sqlite3
from pathlib import Path

import pytest

from mcp_server.content_loop import collect, store
from mcp_server.db import database

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db_path)
    item = store.create_item("采集测试", slug="collect-item")
    return {"db": db_path, "item_id": item["id"]}


def _rows(db_path, sql, args=()):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


# ─── 评论采集 ────────────────────────────────────────────────────────────────


def test_collect_xiaohongshu_fixture(env):
    raw = _load("comments_xiaohongshu.json")
    out = collect.collect_comments(env["item_id"], "xiaohongshu", raw)
    assert out["ok"] is True
    assert out["seen"] == 5 and out["inserted"] == 5 and out["updated"] == 0
    assert out["platform"] == "xiaohongshu"

    rows = _rows(env["db"], "SELECT * FROM comment_threads ORDER BY rowid")
    assert len(rows) == 5
    for r in rows:
        assert r["content_item_id"] == env["item_id"]
        assert r["platform"] == "xiaohongshu"
        assert r["first_seen_at"] and r["last_seen_at"]
        assert r["status"] == "new"

    parents = {r["platform_comment_id"]: r for r in rows}
    subs = [r for r in rows if r["parent_id"] is not None]
    assert len(subs) == 3
    for sub in subs:
        assert sub["parent_id"] in parents
        assert parents[sub["parent_id"]]["parent_id"] is None
    assert parents["xhs-c-1001"]["author"] == "小鹿不迷路"
    assert parents["xhs-c-1001"]["text"] == "求链接，油头能用吗"


def test_collect_is_idempotent(env):
    raw = _load("comments_xiaohongshu.json")
    first = collect.collect_comments(env["item_id"], "xiaohongshu", raw)
    assert first["inserted"] == 5
    before = {r["platform_comment_id"]: r["first_seen_at"]
              for r in _rows(env["db"], "SELECT * FROM comment_threads")}

    second = collect.collect_comments(env["item_id"], "xiaohongshu", raw)
    assert second["ok"] is True
    assert second["inserted"] == 0 and second["updated"] == 5 and second["seen"] == 5

    after_rows = _rows(env["db"], "SELECT * FROM comment_threads")
    assert len(after_rows) == 5
    for r in after_rows:
        assert r["first_seen_at"] == before[r["platform_comment_id"]]


def test_duplicate_comment_in_same_payload_only_one_row(env):
    canonical = [
        {"platform_comment_id": "dup-1", "parent_id": None, "author": "a",
         "text": "第一次", "created_at": "2026-12-25T01:00:00+00:00"},
        {"platform_comment_id": "dup-1", "parent_id": None, "author": "a",
         "text": "第二次", "created_at": "2026-12-25T01:00:00+00:00"},
    ]
    out = collect.collect_comments(env["item_id"], "douyin", canonical)
    assert out["ok"] is True
    assert out["inserted"] == 1 and out["updated"] == 1
    rows = _rows(env["db"], "SELECT * FROM comment_threads")
    assert len(rows) == 1 and rows[0]["text"] == "第二次"


def test_douyin_collect_and_json_str_raw(env):
    raw_str = (FIXTURES / "comments_douyin.json").read_text(encoding="utf-8")
    out = collect.collect_comments(env["item_id"], "douyin", raw_str)
    assert out["ok"] is True and out["seen"] == 4 and out["inserted"] == 4
    rows = _rows(env["db"], "SELECT * FROM comment_threads")
    subs = [r for r in rows if r["parent_id"] is not None]
    assert len(subs) == 2
    assert {r["parent_id"] for r in subs} == {"dy-2001", "dy-2002"}


def test_unknown_platform_returns_structured_failure(env):
    out = collect.collect_comments(env["item_id"], "kuaishou", {"anything": 1})
    assert out["ok"] is False
    assert out["error"] == "unknown_platform"
    assert "xiaohongshu" in out["available"] and "douyin" in out["available"]
    assert _rows(env["db"], "SELECT * FROM comment_threads") == []


def test_empty_raw_structured_failure(env):
    out = collect.collect_comments(env["item_id"], "xiaohongshu", {})
    assert out["ok"] is False
    assert "comments" in out["error"] or "data" in out["error"]
    assert "comments" in out.get("missing", [])
    assert _rows(env["db"], "SELECT * FROM comment_threads") == []


def test_missing_id_aborts_whole_batch(env):
    raw = {"data": {"comments": [
        {"id": "ok-1", "content": "好的", "user_info": {"nickname": "a"}},
        {"content": "缺 id", "user_info": {"nickname": "b"}},
    ]}}
    out = collect.collect_comments(env["item_id"], "xiaohongshu", raw)
    assert out["ok"] is False
    assert "id" in out.get("missing", [])
    assert "第 1 条" in out["error"]
    assert _rows(env["db"], "SELECT * FROM comment_threads") == []


def test_invalid_json_string_raw(env):
    out = collect.collect_comments(env["item_id"], "xiaohongshu", "{bad json")
    assert out["ok"] is False and "invalid_raw_json" in out["error"]


def test_collect_unknown_item(env):
    out = collect.collect_comments("no-such-item", "xiaohongshu",
                                   _load("comments_xiaohongshu.json"))
    assert out["ok"] is False and out["error"] == "content_item_not_found"
    assert _rows(env["db"], "SELECT * FROM comment_threads") == []


def test_collect_accepts_slug_as_content_item_id(env):
    out = collect.collect_comments("collect-item", "douyin", _load("comments_douyin.json"))
    assert out["ok"] is True and out["inserted"] == 4
    rows = _rows(env["db"], "SELECT DISTINCT content_item_id FROM comment_threads")
    assert rows == [{"content_item_id": env["item_id"]}]


# ─── 评论查询 ────────────────────────────────────────────────────────────────


def test_list_comments_filters_and_limit(env):
    collect.collect_comments(env["item_id"], "xiaohongshu", _load("comments_xiaohongshu.json"))
    collect.collect_comments(env["item_id"], "douyin", _load("comments_douyin.json"))
    other = store.create_item("别的")
    collect.collect_comments(other["id"], "douyin", {"comments": [
        {"cid": "other-1", "text": "别的内容", "user": {"nickname": "z"}},
    ]})

    mine = collect.list_comments(content_item_id=env["item_id"])
    assert len(mine) == 9
    for t in mine:
        assert {"platform", "platform_comment_id", "parent_id", "author", "text",
                "category", "status", "first_seen_at", "last_seen_at"} <= set(t)

    only_xhs = collect.list_comments(content_item_id=env["item_id"], platform="xiaohongshu")
    assert len(only_xhs) == 5
    top = [t for t in only_xhs if t["parent_id"] is None]
    subs = [t for t in only_xhs if t["parent_id"] is not None]
    assert len(top) == 2 and len(subs) == 3

    assert len(collect.list_comments(content_item_id=env["item_id"], limit=2)) == 2
    assert collect.list_comments(content_item_id=env["item_id"], status="replied") == []
    assert len(collect.list_comments(content_item_id=env["item_id"], status="new")) == 9
    assert len(collect.list_comments(content_item_id=other["id"])) == 1

    with pytest.raises(ValueError, match="invalid_limit"):
        collect.list_comments(limit=0)


# ─── 指标采集 ────────────────────────────────────────────────────────────────


def test_metrics_collect_success(env):
    raw = _load("metrics_xiaohongshu.json")
    out = collect.collect_metrics(env["item_id"], "xiaohongshu", raw,
                                  source="fixture", fetched_at="2026-12-26T03:00:00+00:00")
    assert out["ok"] is True and out["status"] == "ok"
    assert out["metrics"] == {"views": 12800, "likes": 860, "comments": 74,
                              "collects": 530, "shares": 96}
    assert isinstance(out["snapshot_id"], int)

    rows = _rows(env["db"], "SELECT * FROM metrics_snapshots")
    assert len(rows) == 1
    payload = json.loads(rows[0]["payload"])
    assert payload["status"] == "ok"
    assert payload["metrics"] == out["metrics"]
    assert payload["raw"] == raw
    assert rows[0]["source"] == "fixture"
    assert rows[0]["fetched_at"] == "2026-12-26T03:00:00+00:00"

    q = collect.query_metrics(content_item_id=env["item_id"])
    assert len(q) == 1
    assert q[0]["status"] == "ok" and q[0]["metrics"]["views"] == 12800
    assert q[0]["error"] is None
    assert q[0]["id"] == out["snapshot_id"]


def test_metrics_collect_douyin_fixture(env):
    out = collect.collect_metrics(env["item_id"], "douyin", _load("metrics_douyin.json"))
    assert out["ok"] is True
    assert out["metrics"] == {"views": 8300, "likes": 410, "comments": 25,
                              "collects": 66, "shares": 40}


def test_metrics_error_payload_writes_null_metrics(env):
    out = collect.collect_metrics(env["item_id"], "douyin",
                                  {"status": "error", "error": "login expired"})
    assert out["ok"] is False and out["status"] == "error"
    assert out["metrics"] is None and out["error"]

    rows = _rows(env["db"], "SELECT * FROM metrics_snapshots")
    assert len(rows) == 1
    payload = json.loads(rows[0]["payload"])
    assert payload["status"] == "error"
    assert payload["metrics"] is None
    assert "login expired" in payload["error"]
    assert all(v is None for v in payload["metrics"].values()) if payload["metrics"] else True

    q = collect.query_metrics(content_item_id=env["item_id"], platform="douyin")
    assert len(q) == 1
    assert q[0]["status"] == "error" and q[0]["metrics"] is None
    assert "login expired" in q[0]["error"]


def test_metrics_missing_numeric_field_writes_error(env):
    raw = {"views": 100}   # 缺 likes / comments / collects / shares
    out = collect.collect_metrics(env["item_id"], "xiaohongshu", raw)
    assert out["ok"] is False and out["status"] == "error"
    assert "likes" in out["error"]
    rows = _rows(env["db"], "SELECT * FROM metrics_snapshots")
    payload = json.loads(rows[0]["payload"])
    assert payload["status"] == "error" and payload["metrics"] is None
    assert "likes" in payload["error"]


def test_metrics_same_day_upsert_keeps_latest(env):
    raw1 = {"views": 100, "likes": 1, "comments": 1, "collects": 1, "shares": 1}
    raw2 = {"views": 200, "likes": 2, "comments": 2, "collects": 2, "shares": 2}
    a = collect.collect_metrics(env["item_id"], "xiaohongshu", raw1,
                                fetched_at="2026-12-25T01:00:00+00:00")
    b = collect.collect_metrics(env["item_id"], "xiaohongshu", raw2,
                                fetched_at="2026-12-25T09:00:00+00:00")
    assert a["snapshot_id"] == b["snapshot_id"]

    rows = _rows(env["db"], "SELECT * FROM metrics_snapshots")
    assert len(rows) == 1
    assert rows[0]["fetched_at"] == "2026-12-25T09:00:00+00:00"

    q = collect.query_metrics(content_item_id=env["item_id"], platform="xiaohongshu")
    assert len(q) == 1 and q[0]["metrics"]["views"] == 200


def test_metrics_next_day_creates_second_row_and_orders(env):
    raw = {"views": 100, "likes": 1, "comments": 1, "collects": 1, "shares": 1}
    collect.collect_metrics(env["item_id"], "xiaohongshu", raw,
                            fetched_at="2026-12-25T09:00:00+00:00")
    collect.collect_metrics(env["item_id"], "xiaohongshu",
                            {**raw, "views": 300}, fetched_at="2026-12-26T02:00:00+00:00")
    q = collect.query_metrics(content_item_id=env["item_id"], platform="xiaohongshu")
    assert [r["metrics"]["views"] for r in q] == [100, 300]
    assert [r["fetched_at"] for r in q] == ["2026-12-25T09:00:00+00:00",
                                            "2026-12-26T02:00:00+00:00"]


def test_metrics_unregistered_platform_canonical_passthrough(env):
    canonical = {"views": 55, "likes": 5, "comments": 1, "collects": 2, "shares": 0}
    out = collect.collect_metrics(env["item_id"], "kuaishou", canonical)
    assert out["ok"] is True and out["metrics"] == canonical
    rows = _rows(env["db"], "SELECT * FROM metrics_snapshots")
    assert rows[0]["platform"] == "kuaishou"
    payload = json.loads(rows[0]["payload"])
    assert payload["platform"] == "kuaishou"
    assert payload["metrics"] == canonical


def test_metrics_query_filters_since_until_and_limit(env):
    raw = {"views": 10, "likes": 1, "comments": 1, "collects": 1, "shares": 1}
    for day in ("2026-12-24", "2026-12-25", "2026-12-26"):
        collect.collect_metrics(env["item_id"], "xiaohongshu", raw,
                                fetched_at=f"{day}T03:00:00+00:00")

    since = collect.query_metrics(content_item_id=env["item_id"], since="2026-12-25")
    assert [r["fetched_at"][:10] for r in since] == ["2026-12-25", "2026-12-26"]

    until = collect.query_metrics(content_item_id=env["item_id"], until="2026-12-25")
    assert [r["fetched_at"][:10] for r in until] == ["2026-12-24", "2026-12-25"]

    window = collect.query_metrics(content_item_id=env["item_id"],
                                   since="2026-12-25", until="2026-12-25")
    assert [r["fetched_at"][:10] for r in window] == ["2026-12-25"]

    assert len(collect.query_metrics(content_item_id=env["item_id"], limit=2)) == 2
    with pytest.raises(ValueError, match="invalid_limit"):
        collect.query_metrics(limit=-1)


def test_metrics_collect_unknown_item_and_bad_json(env):
    out = collect.collect_metrics("nope", "xiaohongshu", _load("metrics_xiaohongshu.json"))
    assert out["ok"] is False and out["error"] == "content_item_not_found"
    assert _rows(env["db"], "SELECT * FROM metrics_snapshots") == []

    bad = collect.collect_metrics(env["item_id"], "xiaohongshu", "{not-json")
    assert bad["ok"] is False and bad["status"] == "error"
    rows = _rows(env["db"], "SELECT * FROM metrics_snapshots")
    assert len(rows) == 1
    assert json.loads(rows[0]["payload"])["metrics"] is None


def test_query_metrics_missing_table_returns_empty(tmp_path, monkeypatch):
    bare = tmp_path / "bare.db"
    sqlite3.connect(str(bare)).close()
    monkeypatch.setattr(database, "DB_PATH", bare)
    assert collect.query_metrics() == []
    assert collect.list_comments() == []

def test_metrics_collect_default_source_and_trust_flags(env):
    raw = _load("metrics_xiaohongshu.json")
    out = collect.collect_metrics(env["item_id"], "xiaohongshu", raw,
                                  fetched_at="2026-12-26T03:00:00+00:00")
    assert out["ok"] is True
    rows = _rows(env["db"], "SELECT source FROM metrics_snapshots")
    assert rows[0]["source"] == "manual:metrics_collect"
    q = collect.query_metrics(content_item_id=env["item_id"])
    assert q[0]["source_trusted"] is True
    assert q[0]["source_reason"] == "ok"

    demo = collect.collect_metrics(env["item_id"], "xiaohongshu", raw,
                                   source="demo:mock",
                                   fetched_at="2026-12-26T04:00:00+00:00")
    assert demo["ok"] is True
    q2 = collect.query_metrics(content_item_id=env["item_id"])
    demo_row = next(r for r in q2 if r["id"] == demo["snapshot_id"])
    assert demo_row["source_trusted"] is False
    assert demo_row["source_reason"] == "excluded_source"
