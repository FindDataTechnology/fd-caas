"""M1 add-video-content-loop（卡 1.5）：8 个 MCP 工具（mcp_server.tools.content_loop）。"""

import asyncio
import json
from pathlib import Path

import pytest

from mcp_server.db import database
from mcp_server.tools import content_loop as tools

FIXTURES = Path(__file__).parent / "fixtures"
TOOL_NAMES = [
    "content_item_create", "content_item_get", "content_item_list", "content_item_update",
    "engagement_collect", "engagement_list", "metrics_collect", "metrics_query",
]


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _advance_to(item_id, target):
    chain = ["idea", "scripted", "produced", "reviewed", "confirmed",
             "publishing", "published"]
    for step in chain[1:chain.index(target) + 1]:
        if step == "reviewed":
            # M7 审片闸：reviewed 只能经 review_submit(passed=True) 进入
            rv = tools.review_submit(item_id, True)
            assert rv["ok"] is True and rv["status"] == "reviewed"
        else:
            tools.content_item_update(item_id, status=step)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "vaas.db"
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(database, "VAAS_ROOT", tmp_path)
    database.init_schema(db_path)
    return {"db": db_path}


def test_eight_tools_exported_and_registered(env):
    for name in TOOL_NAMES:
        assert callable(getattr(tools, name)), f"missing tool {name}"

    import importlib

    main_mod = importlib.import_module("mcp_server.main")

    async def names():
        return {t.name for t in await main_mod.mcp.list_tools()}

    registered = asyncio.run(names())
    for name in TOOL_NAMES:
        assert name in registered, f"tool not registered in main: {name}"


def test_ledger_tools_roundtrip(env):
    created = tools.content_item_create("首条内容", slug="demo-1", campaign="c1",
                                        script={"hook": "第一句"})
    assert created["status"] == "idea" and created["id"]
    assert tools.content_item_get(created["id"]) == created
    assert tools.content_item_get("demo-1") == created

    listed = tools.content_item_list(campaign="c1")
    assert listed["count"] == 1 and listed["items"][0]["id"] == created["id"]
    assert tools.content_item_list(status="published")["count"] == 0

    with pytest.raises(ValueError, match="not_found"):
        tools.content_item_get("nope")

    updated = tools.content_item_update(created["id"], status="scripted",
                                        script=json.dumps({"hook": "JSON 字符串"}))
    assert updated["status"] == "scripted"
    assert updated["script"] == {"hook": "JSON 字符串"}

    with pytest.raises(ValueError) as excinfo:
        tools.content_item_update(created["id"], status="published")
    assert "scripted" in str(excinfo.value) and "scripted" not in ("published",)
    assert tools.content_item_get(created["id"])["status"] == "scripted"


def test_engagement_tools(env):
    item = tools.content_item_create("评论测试")
    out = tools.engagement_collect(item["id"], "xiaohongshu", _load("comments_xiaohongshu.json"))
    assert out["ok"] is True and out["seen"] == 5 and out["inserted"] == 5 and out["updated"] == 0

    out2 = tools.engagement_collect(item["id"], "xiaohongshu",
                                    json.dumps(_load("comments_xiaohongshu.json")))
    assert out2["ok"] is True and out2["inserted"] == 0 and out2["updated"] == 5

    listed = tools.engagement_list(content_item_id=item["id"])
    assert listed["count"] == 5 and len(listed["threads"]) == 5
    assert tools.engagement_list(content_item_id=item["id"], limit=2)["count"] == 2
    assert tools.engagement_list(platform="douyin")["count"] == 0

    unknown = tools.engagement_collect(item["id"], "kuaishou", {"x": 1})
    assert unknown["ok"] is False and unknown["error"] == "unknown_platform"
    assert "xiaohongshu" in unknown["available"]

    bad = tools.engagement_collect(item["id"], "xiaohongshu", {})
    assert bad["ok"] is False and bad["error"]
    assert tools.engagement_list(content_item_id=item["id"])["count"] == 5


def test_metrics_tools(env):
    item = tools.content_item_create("指标测试")
    _advance_to(item["id"], "published")

    collected = tools.metrics_collect(item["id"], "xiaohongshu",
                                      _load("metrics_xiaohongshu.json"),
                                      source="fixture",
                                      fetched_at="2026-12-26T03:00:00+00:00")
    assert collected["ok"] is True and collected["status"] == "ok"
    assert collected["metrics"]["views"] == 12800
    assert collected["snapshot_id"] is not None

    queried = tools.metrics_query(content_item_id=item["id"])
    assert queried["count"] == 1
    snap = queried["snapshots"][0]
    assert snap["status"] == "ok" and snap["metrics"]["views"] == 12800
    assert snap["fetched_at"] == "2026-12-26T03:00:00+00:00"

    err = tools.metrics_collect(item["id"], "douyin",
                                {"status": "error", "error": "login expired"})
    assert err["ok"] is False and err["status"] == "error" and err["metrics"] is None
    q2 = tools.metrics_query(content_item_id=item["id"], platform="douyin")
    assert q2["count"] == 1 and q2["snapshots"][0]["status"] == "error"
    assert "login expired" in q2["snapshots"][0]["error"]

    assert tools.metrics_query(content_item_id=item["id"], since="2026-12-27")["count"] == 0


def test_end_to_end_ledger_to_published_then_collect(env):
    item = tools.content_item_create("端到端", slug="e2e-1")
    _advance_to(item["id"], "published")
    assert tools.content_item_get("e2e-1")["status"] == "published"

    c = tools.engagement_collect(item["id"], "douyin", _load("comments_douyin.json"))
    m = tools.metrics_collect(item["id"], "douyin", _load("metrics_douyin.json"))
    assert c["ok"] is True and m["ok"] is True
    assert tools.engagement_list(content_item_id=item["id"])["count"] == 4
    assert tools.metrics_query(content_item_id=item["id"])["snapshots"][0]["metrics"]["views"] == 8300