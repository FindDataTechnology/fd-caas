"""M2 add-video-content-attribution（工具层）：lessons_derive / lessons_list 端到端 + 注册面。"""

import json
import re
import sqlite3
from pathlib import Path

import pytest

from mcp_server.db import database
from mcp_server.tools import content_loop as tools

MCP_DIR = Path(__file__).parent.parent
ALL_TRUE = {"copyright": True, "captions": True, "claims": True, "platform_policy": True}
D1 = "2026-12-23T01:00:00+00:00"
D2 = "2026-12-24T01:00:00+00:00"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db)
    return {"db": db}


def _publish(title, slug):
    item = tools.content_item_create(title=title, slug=slug)
    item_id = item["id"]
    tools.content_item_update(item_id, status="scripted")
    tools.content_item_update(item_id, status="produced")
    assert tools.review_submit(item_id, True, checks=dict(ALL_TRUE), reviewer="rv")["ok"] is True
    for step in ("confirmed", "publishing", "published"):
        tools.content_item_update(item_id, status=step)
    return item_id


def _collect_two_days(item_id, metrics):
    for fetched_at in (D1, D2):
        r = tools.metrics_collect(item_id, "xiaohongshu", metrics, fetched_at=fetched_at)
        assert r["ok"] is True


def _seed_three():
    ids = {}
    for title, likes in (("probe-a", 135), ("probe-b", 50), ("probe-c", 30)):
        iid = _publish(title, title)
        _collect_two_days(iid, {"views": 1000, "likes": likes, "comments": 10,
                                "collects": 10, "shares": 5})
        ids[title] = iid
    return ids


def test_lessons_derive_insufficient_sample(env):
    iid = _publish("probe-only", "probe-only")
    _collect_two_days(iid, {"views": 1000, "likes": 100, "comments": 10,
                            "collects": 10, "shares": 5})
    r = tools.lessons_derive()
    assert r["ok"] is False and r["error"] == "insufficient_sample"
    assert r["have"] == 1 and r["need"] == 3 and r["message"]
    assert tools.lessons_list()["count"] == 0


def test_lessons_derive_end_to_end(env):
    ids = _seed_three()
    conn = sqlite3.connect(str(env["db"]))
    try:
        for i in range(3):
            conn.execute(
                "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
                " first_seen_at, last_seen_at, status) VALUES (?,?,?,?,?,?,?)",
                (f"th{i}", ids["probe-a"], "xiaohongshu", f"p{i}", D1, D1, "new"))
        conn.commit()
    finally:
        conn.close()

    r = tools.lessons_derive()
    assert r["ok"] is True and r["written"] >= 1
    assert r["sample_size"] == {"items": 3, "days": 2}
    assert f"lesson-top-item-{ids['probe-a']}" in [x["id"] for x in r["lessons"]]
    assert f"lesson-comment-top-{ids['probe-a']}" in [x["id"] for x in r["lessons"]]

    listed = tools.lessons_list()
    assert listed["count"] == r["written"]
    by_id = {it["id"]: it for it in listed["items"]}
    top = by_id[f"lesson-top-item-{ids['probe-a']}"]
    assert isinstance(top["note"], dict)
    assert "相关（小样本，非因果）" in top["note"]["observation"]
    assert top["note"]["evidence"]["engagement_rate"] == 0.16
    assert top["expired"] is False

    only_a = tools.lessons_list(content_item_id=ids["probe-a"])
    assert only_a["count"] >= 1
    assert all(it["content_item_id"] == ids["probe-a"] for it in only_a["items"])

    # 重跑幂等
    r2 = tools.lessons_derive()
    assert r2["ok"] is True
    assert tools.lessons_list()["count"] == listed["count"]

    # limit
    assert tools.lessons_list(limit=1)["count"] == 1
    # valid_only=False 也照常返回
    assert tools.lessons_list(valid_only=False)["count"] == listed["count"]


def test_lessons_list_is_read_only(env):
    _seed_three()
    tools.lessons_derive()
    conn = sqlite3.connect(str(env["db"]))
    try:
        before = conn.execute("SELECT COUNT(*) FROM content_notes").fetchone()[0]
    finally:
        conn.close()
    tools.lessons_list()
    conn = sqlite3.connect(str(env["db"]))
    try:
        after = conn.execute("SELECT COUNT(*) FROM content_notes").fetchone()[0]
    finally:
        conn.close()
    assert before == after == 1  # 无评论 → 只有规则 B 一条


def test_lessons_tools_registered():
    main_src = (MCP_DIR / "mcp_server" / "main.py").read_text(encoding="utf-8")
    surface = json.loads((MCP_DIR / "tool-surface.json").read_text(encoding="utf-8"))
    grp = next(g for g in surface["tool_groups"] if g["group"] == "content-loop")
    for name in ("lessons_derive", "lessons_list"):
        assert name in main_src
        assert name in grp["tools"]
        assert name in surface["rules"]["internal_tools"]
    hosted = (MCP_DIR / "tests" / "test_hosted_surface.py").read_text(encoding="utf-8")
    assert re.search(r"def test_stdio_surface_is_\d+_exact", hosted)
    assert '"lessons_derive"' in hosted and '"lessons_list"' in hosted