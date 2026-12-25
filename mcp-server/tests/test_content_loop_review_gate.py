"""M7 add-video-review-gate（卡 1.2）：content_item_update 旁路闸 + publish_record 分发闸（tmp sqlite）。"""

import sqlite3

import pytest

from mcp_server.content_loop import review
from mcp_server.db import database, insert_asset
from mcp_server.tools import content_loop as tools
from mcp_server.tools.publish import publish_record

ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}


def _rows(db, sql, args=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _make_produced(slug):
    """content_item_create → scripted → produced，返回 item。"""
    item = tools.content_item_create(title="审片闸测试", slug=slug)
    tools.content_item_update(item["id"], status="scripted")
    out = tools.content_item_update(item["id"], status="produced")
    assert out["status"] == "produced"
    return out


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    return {"db": db}


# ─── content_item_update 旁路闸 ───────────────────────────────────────────────


def test_update_to_reviewed_without_review_is_rejected(env):
    item = _make_produced("update-gate")
    out = tools.content_item_update(item["id"], status="reviewed")
    assert out["ok"] is False and out["error"] == "review_required"
    assert "review_submit" in out["message"]
    assert tools.content_item_get(item["id"])["status"] == "produced"


def test_update_to_reviewed_with_failed_review_is_rejected(env):
    item = _make_produced("update-gate-fail")
    out = tools.content_item_update(item["id"], status="reviewed", review={"passed": False})
    assert out["ok"] is False and out["error"] == "review_required"
    assert tools.content_item_get(item["id"])["status"] == "produced"


def test_update_to_reviewed_with_passed_review_is_allowed(env):
    item = _make_produced("update-gate-ok")
    out = tools.content_item_update(item["id"], status="reviewed", review={"passed": True})
    assert out["status"] == "reviewed"
    assert out["review"]["passed"] is True


def test_update_to_reviewed_accepts_json_string_review(env):
    item = _make_produced("update-gate-str")
    rejected = tools.content_item_update(item["id"], status="reviewed", review='{"passed": false}')
    assert rejected["ok"] is False and rejected["error"] == "review_required"
    ok = tools.content_item_update(item["id"], status="reviewed", review='{"passed": true}')
    assert ok["status"] == "reviewed"


def test_update_to_reviewed_uses_stored_review_when_not_given(env):
    item = _make_produced("update-gate-stored")
    rv = tools.review_submit(item["id"], False, issues=["字幕"], reviewer="rv")
    assert rv["ok"] is True
    out = tools.content_item_update(item["id"], status="reviewed")
    assert out["ok"] is False and out["error"] == "review_required"


# ─── publish_record 分发闸 ────────────────────────────────────────────────────


def test_publish_record_blocked_until_reviewed(env):
    item = _make_produced("s1")
    insert_asset(type="video", slug="s1", stage="rendered")

    with pytest.raises(ValueError) as exc:
        publish_record("s1", "xiaohongshu", url="https://x/1")
    msg = str(exc.value)
    assert "produced" in msg and "需先过审片闸" in msg
    assert _rows(env["db"], "SELECT COUNT(*) AS c FROM distribution")[0]["c"] == 0
    assert _rows(env["db"], "SELECT stage FROM assets WHERE slug='s1'")[0]["stage"] == "rendered"

    rv = tools.review_submit(item["id"], True, checks=dict(ALL_TRUE), reviewer="rv")
    assert rv["ok"] is True

    out = publish_record("s1", "xiaohongshu", url="https://x/1")
    assert out["status"] == "uploaded"
    assert _rows(env["db"], "SELECT COUNT(*) AS c FROM distribution")[0]["c"] == 1
    assert _rows(env["db"], "SELECT stage FROM assets WHERE slug='s1'")[0]["stage"] == "published"


def test_publish_record_legacy_asset_without_content_item_passes(env):
    insert_asset(type="video", slug="legacy-1", stage="rendered")
    out = publish_record("legacy-1", "douyin")
    assert out["status"] == "uploaded"
    assert _rows(env["db"], "SELECT COUNT(*) AS c FROM distribution")[0]["c"] == 1


def test_publish_record_rejects_scripted_item(env):
    item = tools.content_item_create(title="scripted 内容", slug="s2")
    tools.content_item_update(item["id"], status="scripted")
    insert_asset(type="video", slug="s2", stage="rendered")
    with pytest.raises(ValueError) as exc:
        publish_record("s2", "douyin")
    assert "scripted" in str(exc.value) and "需先过审片闸" in str(exc.value)


# ─── 注册面 ───────────────────────────────────────────────────────────────────


def test_review_submit_registered_on_surface():
    import json
    from pathlib import Path
    mcp_dir = Path(__file__).parent.parent
    surface = json.loads((mcp_dir / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    assert "review_submit" in grp["tools"]
    assert "review_submit" in surface["rules"]["internal_tools"]
    assert "review_submit" in (mcp_dir / "mcp_server" / "main.py").read_text(encoding="utf-8")
    assert "distribution_gate_error" in (mcp_dir / "mcp_server" / "tools" / "publish.py").read_text(encoding="utf-8")
    hosted = (mcp_dir / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    import re as _re
    assert _re.search(r"def test_stdio_surface_is_\d+_exact", hosted)
