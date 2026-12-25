"""M1 add-video-content-loop（卡 1.2）：state 状态机 + store 台账写读面。"""

import sqlite3

import pytest

from mcp_server.content_loop import state, store
from mcp_server.db import database

FULL_CHAIN = ["idea", "scripted", "produced", "reviewed", "confirmed",
              "publishing", "published", "engaging", "analyzed", "learned"]


@pytest.fixture()
def db(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db_path)
    return db_path


# ─── state 状态机（纯函数） ──────────────────────────────────────────────────


def test_transition_table_matches_spec():
    assert state.CONTENT_STATUSES == tuple(FULL_CHAIN)
    assert state.ALLOWED_TRANSITIONS == {
        "idea": ("scripted",),
        "scripted": ("produced",),
        "produced": ("reviewed", "scripted"),
        "reviewed": ("confirmed", "produced", "scripted"),
        "confirmed": ("publishing", "reviewed"),
        "publishing": ("published",),
        "published": ("engaging",),
        "engaging": ("analyzed",),
        "analyzed": ("learned",),
        "learned": (),
    }
    assert state.validate_transition("idea", "idea") is True   # 同状态幂等


def test_validate_transition_illegal_message_contains_current_and_allowed():
    with pytest.raises(ValueError) as excinfo:
        state.validate_transition("idea", "published")
    msg = str(excinfo.value)
    assert "idea" in msg and "scripted" in msg and "published" in msg

    with pytest.raises(ValueError) as excinfo2:
        state.validate_transition("learned", "idea")
    assert "无（终态）" in str(excinfo2.value)


# ─── store.create_item ──────────────────────────────────────────────────────


def test_create_item_defaults_and_get(db):
    row = store.create_item("首条内容", slug="demo-1", campaign="c1")
    assert row["id"]
    assert row["status"] == "idea"
    assert row["title"] == "首条内容"
    assert row["slug"] == "demo-1"
    assert row["campaign"] == "c1"
    assert row["created_at"] and row["updated_at"]
    assert row["distributions"] == []

    by_id = store.get_item(row["id"])
    by_slug = store.get_item("demo-1")
    assert by_id == row
    assert by_slug == row


def test_create_item_without_slug_and_json_fields(db):
    row = store.create_item(
        "带 JSON",
        source_evidence={"source": "hot-list", "score": 0.8},
        script={"hook": "3 秒反转", "lines": ["第一句", "第二句"]},
        storyboard='{"shots": [{"idx": 1}]}',   # JSON str 也接受
    )
    assert row["slug"] is None
    assert row["source_evidence"] == {"source": "hot-list", "score": 0.8}
    assert row["script"] == {"hook": "3 秒反转", "lines": ["第一句", "第二句"]}
    assert row["storyboard"] == {"shots": [{"idx": 1}]}
    assert row["review"] is None and row["variants"] is None and row["engagement"] is None


def test_create_item_validation(db):
    with pytest.raises(ValueError, match="title_required"):
        store.create_item("  ")
    store.create_item("one", slug="dup-slug")
    with pytest.raises(ValueError, match="slug_exists"):
        store.create_item("two", slug="dup-slug")
    with pytest.raises(ValueError, match="invalid_json:script"):
        store.create_item("bad", script="{not json")


# ─── store.update_item：状态机 ───────────────────────────────────────────────


def test_walk_full_chain(db):
    row = store.create_item("链上推进")
    for target in FULL_CHAIN[1:]:
        updated = store.update_item(row["id"], status=target)
        assert updated["status"] == target
        assert store.get_item(row["id"])["status"] == target


def test_illegal_transition_rejected_and_row_untouched(db):
    row = store.create_item("非法跃迁")
    with pytest.raises(ValueError) as excinfo:
        store.update_item(row["id"], status="published")
    msg = str(excinfo.value)
    assert "idea" in msg and "scripted" in msg
    assert store.get_item(row["id"])["status"] == "idea"

    with pytest.raises(ValueError, match="未知状态"):
        store.update_item(row["id"], status="nonsense")


@pytest.mark.parametrize("frm,to", [
    ("produced", "scripted"),
    ("reviewed", "produced"),
    ("reviewed", "scripted"),
    ("confirmed", "reviewed"),
])
def test_rollback_transitions_allowed(db, frm, to):
    row = store.create_item(f"打回 {frm}->{to}")
    idx = FULL_CHAIN.index(frm)
    for target in FULL_CHAIN[1:idx + 1]:
        store.update_item(row["id"], status=target)
    assert store.get_item(row["id"])["status"] == frm
    updated = store.update_item(row["id"], status=to)
    assert updated["status"] == to


def test_same_status_idempotent(db):
    row = store.create_item("幂等")
    updated = store.update_item(row["id"], status="idea")
    assert updated["status"] == "idea"


def test_update_unknown_item_raises(db):
    with pytest.raises(ValueError, match="not_found"):
        store.update_item("ci-missing", status="scripted")


# ─── store.update_item：字段与 updated_at ──────────────────────────────────


def test_update_fields_refresh_updated_at(db):
    row = store.create_item("改字段")
    old_updated = row["updated_at"]
    updated = store.update_item(row["id"], script={"hook": "新钩子"}, review='{"passed": true}')
    assert updated["script"] == {"hook": "新钩子"}
    assert updated["review"] == {"passed": True}
    assert updated["status"] == "idea"
    assert updated["updated_at"] >= old_updated
    assert updated["updated_at"] != old_updated or old_updated  # 单调不减

    reloaded = store.get_item(row["id"])
    assert reloaded["script"] == {"hook": "新钩子"}
    assert reloaded["review"] == {"passed": True}


def test_update_status_and_fields_together_validates_first(db):
    row = store.create_item("一起改")
    with pytest.raises(ValueError):
        store.update_item(row["id"], status="published", title="不应写入")
    after = store.get_item(row["id"])
    assert after["status"] == "idea" and after["title"] == "一起改"

    ok = store.update_item(row["id"], status="scripted", title="合法一起改",
                           source_evidence={"k": "v"})
    assert ok["status"] == "scripted" and ok["title"] == "合法一起改"
    assert ok["source_evidence"] == {"k": "v"}


def test_update_json_str_invalid_rejected(db):
    row = store.create_item("坏 JSON")
    with pytest.raises(ValueError, match="invalid_json:variants"):
        store.update_item(row["id"], variants="{oops")
    assert store.get_item(row["id"])["variants"] is None


def test_update_no_args_is_readonly(db):
    row = store.create_item("空更新")
    same = store.update_item(row["id"])
    assert same == row


# ─── store.list_items ──────────────────────────────────────────────────────


def test_list_items_filter_and_limit(db):
    a = store.create_item("A", slug="a", campaign="c1")
    store.update_item(a["id"], status="scripted")
    b = store.create_item("B", slug="b", campaign="c1")
    c = store.create_item("C", slug="c", campaign="c2")
    for step in FULL_CHAIN[1:FULL_CHAIN.index("published") + 1]:
        store.update_item(c["id"], status=step)

    all_items = store.list_items()
    assert len(all_items) == 3
    # updated_at DESC, id ASC
    assert [i["updated_at"] for i in all_items] == sorted(
        [i["updated_at"] for i in all_items], reverse=True)

    published = store.list_items(status="published")
    assert [i["id"] for i in published] == [c["id"]]

    c1 = store.list_items(campaign="c1")
    assert {i["id"] for i in c1} == {a["id"], b["id"]}

    assert len(store.list_items(limit=2)) == 2
    with pytest.raises(ValueError, match="invalid_limit"):
        store.list_items(limit=0)


def test_list_items_empty_or_missing_table(tmp_path, monkeypatch):
    bare = tmp_path / "bare.db"
    sqlite3.connect(str(bare)).close()
    monkeypatch.setattr(database, "DB_PATH", bare)
    assert store.list_items() == []
    assert store.get_item("x") is None


# ─── get_item distributions（slug 关联） ───────────────────────────────────


def test_get_item_distributions_by_slug(db):
    row = store.create_item("带分发", slug="probe-loop-a")
    conn = database.get_connection()
    try:
        conn.execute(
            "INSERT INTO assets (id, slug, type, stage, title) VALUES (?,?,?,?,?)",
            ("asset-1", "probe-loop-a", "video", "published", "成片"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
            ("asset-1", "xiaohongshu", "https://example.invalid/xhs/1", "uploaded"),
        )
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, url, status) VALUES (?,?,?,?)",
            ("asset-1", "douyin", "https://example.invalid/dy/1", "uploaded"),
        )
    finally:
        conn.close()

    by_id = store.get_item(row["id"])
    by_slug = store.get_item("probe-loop-a")
    assert by_id == by_slug
    dists = by_id["distributions"]
    assert len(dists) == 2
    for d in dists:
        assert {"platform", "url", "status"} <= set(d)
    assert {d["platform"] for d in dists} == {"xiaohongshu", "douyin"}