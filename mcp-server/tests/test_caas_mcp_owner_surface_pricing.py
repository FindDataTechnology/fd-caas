"""
Regression tests for four CAAS mcp-server fixes (2026-12-04):

  fix-reference-clips-hosted-global  — maintenance tool off the hosted surface,
                                       delete_asset owner-scoped
  fix-assets-stats-owner-filter      — by_platform / total_distributions owner-scoped
  fix-download-cache-headers         — signed downloads are not cacheable
  fix-source-search-unpriced         — source_search is priced (explicitly free)
                                       and hosted boot refuses unpriced metered tools
"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import (
    init_schema, insert_asset, insert_distribution, get_asset_stats, get_asset,
    delete_asset, record_usage,
)

ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


# ─── #5 reference_clips_check: hosted surface + owner-scoped delete ────────

_PROBE_SRC = """\
import asyncio, importlib, json, os, sys
sys.path.insert(0, ".")
M = importlib.import_module("mcp_server.main")
from fastmcp import Client

async def probe():
    async with Client(M.mcp) as client:
        names = [t.name for t in await client.list_tools()]
        try:
            await client.call_tool("reference_clips_check", {"regenerate_all": True})
            call = "accepted"
        except Exception as e:
            call = f"{type(e).__name__}: {e}"
        return {"names": names, "call": call}

print(json.dumps(asyncio.run(probe())))
"""


def _hosted_probe() -> dict:
    env = {k: v for k, v in os.environ.items() if k != "VAAS_HOSTED"}
    env["VAAS_HOSTED"] = "1"
    env["VAAS_TRANSPORT"] = "http"
    out = subprocess.run(
        [sys.executable, "-c", _PROBE_SRC],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=180,
    )
    assert out.returncode == 0, f"probe failed:\n{out.stderr}"
    return json.loads(out.stdout.strip().splitlines()[-1])


class TestReferenceClipsHostedGlobal:
    def test_hosted_surface_excludes_maintenance_tool(self):
        out = _hosted_probe()
        assert "reference_clips_check" not in out["names"]
        # absent AND not callable: the old implementation accepted the call.
        assert out["call"] != "accepted", out["call"]
        assert "reference_clips_check" in out["call"], out["call"]

    def test_local_admin_keeps_tool(self, monkeypatch):
        from mcp_server.generators import references as R

        calls = []
        monkeypatch.setattr(R, "_ensure_ref",
                            lambda provider, model, voice, regenerate, owner:
                            calls.append((voice.get("id"), owner)) or
                            {"reused": True})
        result = R.reference_clips_check(regenerate_all=True)
        assert calls, "local admin path must still regenerate reference clips"
        assert result["count"] == len(calls)

    def test_delete_asset_only_deletes_named_owner(self):
        a = insert_asset(type="audio", slug="ref-a", owner="alice")
        b = insert_asset(type="audio", slug="ref-b", owner="bob")
        delete_asset(b, owner="alice")           # not alice's row: no-op
        assert get_asset(a) is not None
        assert get_asset(b) is not None
        delete_asset(b, owner="bob")
        assert get_asset(b) is None
        assert get_asset(a) is not None


# ─── #6 assets_stats: cross-tenant distribution leak ────────────────────────

class TestAssetsStatsOwnerFilter:
    def test_zero_publish_tenant_sees_no_platform_rows(self):
        insert_asset(type="image", slug="a1", owner="carol")
        alice = insert_asset(type="video", slug="alice-1", owner="alice")
        bob = insert_asset(type="video", slug="bob-1", owner="bob")
        insert_distribution(alice, "douyin", status="uploaded")
        insert_distribution(alice, "weixin", status="uploaded")
        insert_distribution(bob, "bilibili", status="uploaded")

        stats = get_asset_stats(owner="carol")
        assert stats["by_platform"] == []
        assert stats["total_distributions"] == 0

        alice_stats = get_asset_stats(owner="alice")
        assert alice_stats["total_distributions"] == 2
        assert {p["platform"] for p in alice_stats["by_platform"]} == {"douyin", "weixin"}

    def test_admin_none_sees_all(self):
        alice = insert_asset(type="video", slug="alice-2", owner="alice")
        bob = insert_asset(type="video", slug="bob-2", owner="bob")
        insert_distribution(alice, "douyin", status="uploaded")
        insert_distribution(bob, "bilibili", status="uploaded")
        stats = get_asset_stats()
        assert stats["total_distributions"] == 2
        assert {p["platform"] for p in stats["by_platform"]} == {"douyin", "bilibili"}

    def test_type_and_stage_still_scoped(self):
        insert_asset(type="image", slug="img-a", owner="alice")
        insert_asset(type="video", slug="vid-b", owner="bob")
        stats = get_asset_stats(owner="alice")
        assert stats["by_type"] == [{"type": "image", "count": 1}]
        assert stats["total_assets"] == 1


# ─── #7 signed download responses are not cacheable ─────────────────────────

class TestDownloadCacheHeaders:
    def _client(self, monkeypatch, tmp_path, file_path="images/x/ok.jpg"):
        import importlib
        from starlette.testclient import TestClient
        from mcp_server import hosting as H
        from mcp_server import utils as U

        downloads = tmp_path / "downloads"
        target = downloads / file_path
        target.parent.mkdir(parents=True)
        target.write_bytes(b"private-bytes")
        monkeypatch.setattr(U, "DOWNLOADS_DIR", downloads)
        monkeypatch.setattr(H, "_download_hmac_key", lambda: b"k" * 8)

        main_mod = importlib.import_module("mcp_server.main")
        fake_asset = {"id": "asset-c", "owner": "alice", "file_path": file_path}
        monkeypatch.setattr(main_mod, "get_asset",
                            lambda aid, owner=None: fake_asset)
        return TestClient(main_mod.mcp.http_app()), H

    def test_no_store_and_attachment(self, monkeypatch, tmp_path):
        client, H = self._client(monkeypatch, tmp_path)
        signed = H.sign_download("asset-c", "alice", ttl=60)
        r = client.get("/download/asset-c", params=signed)
        assert r.status_code == 200
        assert r.content == b"private-bytes"
        assert "no-store" in r.headers["cache-control"]
        assert "private" in r.headers["cache-control"]
        assert r.headers.get("pragma") == "no-cache"
        assert r.headers["content-disposition"].startswith("attachment")

    def test_expired_signature_still_403(self, monkeypatch, tmp_path):
        client, H = self._client(monkeypatch, tmp_path)
        signed = H.sign_download("asset-c", "alice", ttl=60)
        signed["exp"] = 1
        assert client.get("/download/asset-c", params=signed).status_code == 403


# ─── #8 source_search pricing + hosted boot coverage ────────────────────────

class TestSourceSearchPricing:
    def test_repo_pricing_covers_source_search_explicitly_free(self):
        from mcp_server.main import EXPLICITLY_FREE_TOOLS, METERED_TOOL_UNITS
        doc = json.loads((ROOT / "pricing.json").read_text(encoding="utf-8"))
        assert doc["source_search"]["source"] == 0.0
        assert "source_search" in EXPLICITLY_FREE_TOOLS
        assert METERED_TOOL_UNITS["source_search"] == {"source"}
        example = json.loads((ROOT / "pricing.example.json").read_text(encoding="utf-8"))
        assert example["source_search"]["source"] == 0.0

    def test_hosted_boot_passes_on_repo_pricing(self, monkeypatch):
        from mcp_server.main import _load_pricing
        monkeypatch.setenv("VAAS_PRICING_FILE", str(ROOT / "pricing.json"))
        doc = _load_pricing(strict=True)
        assert "source_search" in doc

    def test_hosted_boot_refuses_missing_metered_entry(self, monkeypatch, tmp_path):
        from mcp_server.main import _load_pricing
        doc = json.loads((ROOT / "pricing.json").read_text(encoding="utf-8"))
        doc.pop("source_search")
        p = tmp_path / "pricing.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        monkeypatch.setenv("VAAS_PRICING_FILE", str(p))
        with pytest.raises(RuntimeError, match="source_search"):
            _load_pricing(strict=True)

    def test_source_search_units_are_priced(self, monkeypatch, tmp_path):
        import importlib
        from starlette.testclient import TestClient
        pricing = tmp_path / "pricing.json"
        pricing.write_text('{"currency": "CNY", "source_search": {"source": 0.5}}')
        monkeypatch.setenv("VAAS_PRICING_FILE", str(pricing))
        record_usage("alice", "source_search", "papers", None, 4, "source", "source-lane")
        main_mod = importlib.import_module("mcp_server.main")
        body = TestClient(main_mod.mcp.http_app()).get("/usage/summary").json()
        row = next(r for r in body["items"] if r["tool"] == "source_search")
        assert row["amount"] == 2.0
        assert body["total_amount"] == 2.0
