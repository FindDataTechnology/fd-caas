"""M2 add-video-content-attribution（模块层）：样本门 / 规则 A·B·C / 形状与幂等 / lessons_list。"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from mcp_server.content_loop import attribution
from mcp_server.db import database

NOW = datetime(2026, 12, 26, 0, 0, 0, tzinfo=timezone.utc)
D1 = "2026-12-23T01:00:00+00:00"
D2 = "2026-12-24T01:00:00+00:00"


def _metrics(views, likes, comments=0, collects=0, shares=0):
    return {"views": views, "likes": likes, "comments": comments, "collects": collects,
            "shares": shares}


def _add_item(conn, item_id, status="published", title=None):
    conn.execute(
        "INSERT INTO content_items (id, slug, title, status, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?)",
        (item_id, item_id, title or item_id.upper(), status, D1, D1))


def _add_snap(conn, item_id, platform, fetched_at, metrics, status="ok"):
    payload = {"status": status, "metrics": metrics} if status == "ok" else {"status": status}
    conn.execute(
        "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
        " VALUES (?,?,?,?,?)",
        (item_id, platform, fetched_at, "manual:test", json.dumps(payload)))


def _add_comments(conn, item_id, n, platform="xiaohongshu"):
    for i in range(n):
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?)",
            (f"{item_id}-c{i}", item_id, platform, f"{item_id}-p{i}", D1, D1, "new"))


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    c = database.get_connection()
    try:
        yield c
    finally:
        c.close()


def _seed_three(conn):
    """A 0.16 / B 0.075 / C 0.045（各 xiaohongshu 两天同值快照）。"""
    for iid, likes, comments, collects, shares in (
        ("a", 100, 20, 30, 10),
        ("b", 50, 10, 10, 5),
        ("c", 30, 5, 5, 5),
    ):
        _add_item(conn, iid)
        m = _metrics(1000, likes, comments, collects, shares)
        _add_snap(conn, iid, "xiaohongshu", D1, m)
        _add_snap(conn, iid, "xiaohongshu", D2, m)


# ─── 辅助 ─────────────────────────────────────────────────────────────────────


def test_engagement_rate():
    assert attribution.engagement_rate(_metrics(1000, 100, 20, 30, 10)) == pytest.approx(0.16)
    assert attribution.engagement_rate(_metrics(0, 1, 1, 1, 1)) is None


def test_is_ok_snapshot_rejects_bool_and_missing():
    ok = {"status": "ok", "metrics": _metrics(1000, 100, 20, 30, 10)}
    assert attribution._is_ok_snapshot(ok) is True
    bad_bool = {"status": "ok", "metrics": {**_metrics(1000, 1, 0, 0, 0), "likes": True}}
    assert attribution._is_ok_snapshot(bad_bool) is False
    missing = {"status": "ok", "metrics": {"views": 1, "likes": 1}}
    assert attribution._is_ok_snapshot(missing) is False
    assert attribution._is_ok_snapshot({"status": "error"}) is False


def test_select_eligible_items(conn):
    _add_item(conn, "draft-one", status="idea")
    _add_snap(conn, "draft-one", "xiaohongshu", D1, _metrics(1000, 100))
    _add_snap(conn, "draft-one", "xiaohongshu", D2, _metrics(1000, 100))
    for iid in ("z", "a"):
        _add_item(conn, iid)
        _add_snap(conn, iid, "xiaohongshu", D1, _metrics(1000, 100))
        _add_snap(conn, iid, "xiaohongshu", D2, _metrics(1000, 100))
    _add_item(conn, "one-day")
    _add_snap(conn, "one-day", "xiaohongshu", D1, _metrics(1000, 100))
    _add_snap(conn, "one-day", "xiaohongshu", D2, _metrics(1000, 100), status="error")
    elig = attribution.select_eligible_items(conn)
    assert [it["id"] for it in elig] == ["a", "z"]
    assert elig[0]["days"] == ["2026-12-23", "2026-12-24"] and elig[0]["n_ok"] == 2


# ─── 样本门 ───────────────────────────────────────────────────────────────────


def test_insufficient_sample_no_writes(conn):
    _add_item(conn, "a")
    _add_snap(conn, "a", "xiaohongshu", D1, _metrics(1000, 100))
    _add_snap(conn, "a", "xiaohongshu", D2, _metrics(1000, 100))
    r = attribution.derive_lessons(conn, now=NOW)
    assert r["ok"] is False and r["error"] == "insufficient_sample"
    assert r["have"] == 1 and r["need"] == 3 and r["message"]
    assert conn.execute("SELECT COUNT(*) FROM content_notes").fetchone()[0] == 0


def test_insufficient_sample_does_not_touch_existing_lessons(conn):
    conn.execute(
        "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at,"
        " created_at) VALUES ('old','lesson','x',?,0.1,?,?)",
        (json.dumps({"observation": "old"}), "2099-01-01T00:00:00+00:00", D1))
    _add_item(conn, "a")
    _add_snap(conn, "a", "xiaohongshu", D1, _metrics(1000, 100))
    _add_snap(conn, "a", "xiaohongshu", D2, _metrics(1000, 100))
    r = attribution.derive_lessons(conn, now=NOW)
    assert r["ok"] is False
    row = conn.execute("SELECT note, expires_at FROM content_notes WHERE id='old'").fetchone()
    assert json.loads(row["note"]) == {"observation": "old"}
    assert row["expires_at"] == "2099-01-01T00:00:00+00:00"


# ─── 规则与形状 ───────────────────────────────────────────────────────────────


def test_three_items_writes_lessons(conn):
    _seed_three(conn)
    _add_comments(conn, "a", 3)
    _add_comments(conn, "b", 1)
    r = attribution.derive_lessons(conn, now=NOW)
    assert r["ok"] is True and r["written"] == len(r["lessons"]) >= 1
    assert r["sample_size"] == {"items": 3, "days": 2}
    assert r["eligible_items"] == ["a", "b", "c"]
    assert r["lessons"][0]["confidence"] == 0.3
    expires = (NOW + timedelta(days=30)).isoformat(timespec="seconds")
    assert r["lessons"][0]["expires_at"] == expires

    rows = conn.execute("SELECT * FROM content_notes WHERE kind='lesson'").fetchall()
    by_id = {row["id"]: row for row in rows}
    assert len(rows) == r["written"]
    for row in rows:
        note = json.loads(row["note"])
        assert attribution.RELATED_PHRASE in note["observation"]
        assert isinstance(note["evidence"], dict) and note["evidence"]
        assert note["sample_size"] == {"items": 3, "days": 2}
        assert 0 < note["confidence"] <= 0.5
        assert abs(row["confidence"] - note["confidence"]) < 1e-9
        assert row["expires_at"] == expires
        assert note["related_not_causal"] is True
        assert json.loads(row["note"])["kind"] in ("format", "topic")

    # 规则 B：头部 = a（0.16），中位 0.075
    top = by_id["lesson-top-item-a"]
    top_note = json.loads(top["note"])
    assert top_note["kind"] == "topic"
    assert top_note["evidence"]["engagement_rate"] == 0.16
    assert top_note["evidence"]["median_rate"] == 0.075
    assert top_note["evidence"]["per_platform"] == {"xiaohongshu": 0.16}
    assert top["content_item_id"] == "a"
    assert "「A」" in top_note["observation"] and "16.0%" in top_note["observation"]

    # 规则 C：a 3 条，total 4，mean 1.3333，3 >= max(2, 2.6667)
    c_row = by_id["lesson-comment-top-a"]
    c_note = json.loads(c_row["note"])
    assert c_note["kind"] == "topic"
    assert c_note["evidence"] == {"content_item_id": "a", "comments": 3,
                                  "mean_comments": 1.3333, "total_comments": 4}
    assert "（3 条，样本均值 1.3）" in c_note["observation"]
    # 单平台不触发规则 A
    assert not any(k.startswith("lesson-platform-") for k in by_id)


def test_rule_a_platform_gap(conn):
    _seed_three(conn)
    # douyin 上各 item 互动率 0.20 / 0.20 / 0.20 → 均值 0.20 >= 0.09 * 1.2
    for iid in ("a", "b", "c"):
        m = _metrics(1000, 200)
        _add_snap(conn, iid, "douyin", D1, m)
        _add_snap(conn, iid, "douyin", D2, m)
    r = attribution.derive_lessons(conn, now=NOW)
    assert r["ok"] is True
    rows = {row["id"]: row for row in conn.execute(
        "SELECT * FROM content_notes WHERE kind='lesson'").fetchall()}
    assert "lesson-platform-douyin" in rows
    note = json.loads(rows["lesson-platform-douyin"]["note"])
    assert note["kind"] == "format"
    assert note["evidence"]["platform"] == "douyin"
    assert note["evidence"]["baseline"] == {"platform": "xiaohongshu", "mean_rate": 0.0933}
    assert note["evidence"]["content_item_ids"] == ["a", "b", "c"]
    assert rows["lesson-platform-douyin"]["content_item_id"] is None
    assert "平台 douyin 的平均互动率 20.0%（3 条）高于 xiaohongshu 的 9.3%" in note["observation"]
    assert attribution.RELATED_PHRASE in note["observation"]


def test_rule_a_not_triggered_below_gap(conn):
    _seed_three(conn)
    for iid in ("a", "b", "c"):
        m = _metrics(1000, 100)  # 0.10 vs xiaohongshu 均值 0.0933 → 差 < 20%
        _add_snap(conn, iid, "douyin", D1, m)
        _add_snap(conn, iid, "douyin", D2, m)
    attribution.derive_lessons(conn, now=NOW)
    ids = {r[0] for r in conn.execute("SELECT id FROM content_notes WHERE kind='lesson'")}
    assert not any(i.startswith("lesson-platform-") for i in ids)


def test_rule_c_not_triggered_when_spread_thin(conn):
    _seed_three(conn)
    # 每条各 2 条评论：total 6，mean 2.0，2*mean=4 → top 2 < 4 → 不触发
    for iid in ("a", "b", "c"):
        _add_comments(conn, iid, 2)
    attribution.derive_lessons(conn, now=NOW)
    ids = {r[0] for r in conn.execute("SELECT id FROM content_notes WHERE kind='lesson'")}
    assert not any(i.startswith("lesson-comment-top-") for i in ids)


def test_lessons_use_latest_ok_snapshot_and_skip_views_zero(conn):
    _seed_three(conn)
    # a 更新的快照（views=0 → 率 None → 该平台不计入）；但 xiaohongshu 还有旧快照吗？
    # 最新一条是 views=0 → 该 item 的 xiaohongshu 平台无有效 rate → item a 不参与排名
    _add_snap(conn, "a", "xiaohongshu", "2026-12-25T01:00:00+00:00", _metrics(0, 0))
    r = attribution.derive_lessons(conn, now=NOW)
    assert r["ok"] is True
    ids = {row["id"] for row in conn.execute("SELECT id FROM content_notes WHERE kind='lesson'")}
    assert "lesson-top-item-b" in ids  # b 0.075 成为最高
    assert "lesson-top-item-a" not in ids


# ─── 幂等 / 更新 ──────────────────────────────────────────────────────────────


def test_rerun_is_idempotent(conn):
    _seed_three(conn)
    _add_comments(conn, "a", 3)
    attribution.derive_lessons(conn, now=NOW)
    before = sorted(r[0] for r in conn.execute(
        "SELECT id FROM content_notes WHERE kind='lesson'"))
    n_before = conn.execute("SELECT COUNT(*) FROM content_notes").fetchone()[0]
    attribution.derive_lessons(conn, now=NOW)
    after = sorted(r[0] for r in conn.execute(
        "SELECT id FROM content_notes WHERE kind='lesson'"))
    assert after == before
    assert conn.execute("SELECT COUNT(*) FROM content_notes").fetchone()[0] == n_before


def test_rerun_updates_same_id(conn):
    _seed_three(conn)
    _add_comments(conn, "a", 3)
    attribution.derive_lessons(conn, now=NOW)
    first_ids = sorted(r[0] for r in conn.execute("SELECT id FROM content_notes"))
    first = json.loads(conn.execute(
        "SELECT note FROM content_notes WHERE id='lesson-top-item-a'").fetchone()["note"])
    assert first["evidence"]["engagement_rate"] == 0.16
    expires1 = (NOW + timedelta(days=30)).isoformat(timespec="seconds")
    assert conn.execute("SELECT expires_at FROM content_notes WHERE id='lesson-top-item-a'"
                        ).fetchone()["expires_at"] == expires1

    # a 更新一条更高快照（likes 200 → 0.20），仍是头部 → 同 id upsert 更新 note/expires，不追加行
    m = _metrics(1000, 200)
    _add_snap(conn, "a", "xiaohongshu", "2026-12-25T01:00:00+00:00", m)
    r2 = attribution.derive_lessons(conn, now=NOW + timedelta(days=1))
    assert r2["ok"] is True
    rows = conn.execute("SELECT id, note, expires_at FROM content_notes").fetchall()
    assert sorted(row["id"] for row in rows) == first_ids
    by_id = {row["id"]: row for row in rows}
    assert json.loads(by_id["lesson-top-item-a"]["note"])["evidence"]["engagement_rate"] == 0.2
    assert by_id["lesson-top-item-a"]["expires_at"] == (
        NOW + timedelta(days=1) + timedelta(days=30)).isoformat(timespec="seconds")
    assert by_id["lesson-comment-top-a"]["expires_at"] == (
        NOW + timedelta(days=1) + timedelta(days=30)).isoformat(timespec="seconds")


# ─── list_lessons ─────────────────────────────────────────────────────────────


def test_list_lessons_filters_and_expiry(conn):
    _seed_three(conn)
    _add_comments(conn, "a", 3)
    attribution.derive_lessons(conn, now=NOW)
    all_lessons = attribution.list_lessons(conn, now=NOW)["items"]
    assert all_lessons
    for it in all_lessons:
        assert it["kind"] == "lesson" and isinstance(it["note"], dict) and it["expired"] is False
    total = attribution.list_lessons(conn, now=NOW)["count"]

    # 把 lesson-top-item-a 改成已过期
    conn.execute("UPDATE content_notes SET expires_at=? WHERE id='lesson-top-item-a'",
                 ("2026-01-01T00:00:00+00:00",))
    valid = attribution.list_lessons(conn, valid_only=True, now=NOW)
    assert all(it["id"] != "lesson-top-item-a" for it in valid["items"])
    assert valid["count"] == total - 1
    with_expired = attribution.list_lessons(conn, valid_only=False, now=NOW)
    exp = next(it for it in with_expired["items"] if it["id"] == "lesson-top-item-a")
    assert exp["expired"] is True
    assert with_expired["count"] == total

    # 按 content_item 过滤
    only_a = attribution.list_lessons(conn, content_item_id="a", now=NOW)
    assert only_a["count"] >= 1
    assert all(it["content_item_id"] == "a" for it in only_a["items"])

    # limit
    limited = attribution.list_lessons(conn, limit=1, now=NOW)
    assert limited["count"] == 1 and len(limited["items"]) == 1