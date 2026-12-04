"""assets_list must be bounded and pageable regardless of caller-supplied limit.

Negative/oversized limits used to flow straight into SQL `LIMIT ?`; SQLite
treats `LIMIT -1` as "everything", so `assets_list(limit=-1)` returned a
tenant's whole store. Unknown type/stage silently returned an empty set.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import init_schema, insert_asset
from mcp_server.skills.query import list_assets as skill_list_assets
from mcp_server.tools import assets as assets_tool


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


def _seed(n, type="video", owner="service"):
    for i in range(n):
        insert_asset(type=type, slug=f"seed-{type}-{i:04d}", owner=owner)


class TestAssetsListLimit:
    def test_negative_limit_is_clamped_not_unbounded(self):
        _seed(3)
        # old code: LIMIT -1 => all 3. clamped: max(1, -1) == 1.
        out = skill_list_assets(limit=-1)
        assert out["count"] == 1, out

    def test_oversized_limit_caps_at_500_and_flags_truncated(self):
        _seed(510)
        out = skill_list_assets(limit=10**9)
        assert out["count"] == 500, out["count"]
        assert out["truncated"] is True
        assert out["next_offset"] == 500

    def test_offset_pages_through(self):
        _seed(3)
        first = skill_list_assets(limit=2, offset=0)
        assert first["count"] == 2 and first["truncated"] is True
        assert first["next_offset"] == 2
        rest = skill_list_assets(limit=2, offset=2)
        assert rest["count"] == 1 and rest["truncated"] is False
        ids = {i["id"] for i in first["items"]} | {i["id"] for i in rest["items"]}
        assert len(ids) == 3  # no overlap, full coverage

    def test_legal_limit_unchanged(self):
        _seed(3)
        out = skill_list_assets(limit=2)
        assert out["count"] == 2 and out["truncated"] is True

    def test_unknown_type_raises(self):
        _seed(1)
        with pytest.raises(ValueError):
            skill_list_assets(type="totally-not-a-type")

    def test_unknown_stage_raises(self):
        _seed(1)
        with pytest.raises(ValueError):
            skill_list_assets(stage="bogus")

    def test_tool_threads_offset(self, monkeypatch):
        _seed(3)
        monkeypatch.setattr(assets_tool, "current_owner", lambda: None)
        out = assets_tool.assets_list(limit=2, offset=2)
        assert out["count"] == 1, out
