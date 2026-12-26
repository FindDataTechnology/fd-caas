"""
Tests for the unified VAAS MCP Server: asset store, registry, tool surface.
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import mcp_server.db.database as database
from mcp_server.db import (
    init_schema,
    insert_asset,
    get_asset_by_slug,
    list_assets,
    update_asset_stage,
    upsert_variant,
    insert_distribution,
    get_asset_stats,
    get_variants,
)
from mcp_server.utils import generate_slug, validate_slug
from mcp_server.registry import list_generators, dispatch


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Point every DB access at a throwaway database."""
    db = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", db)
    init_schema(db)
    return db


class TestFileManager:
    def test_generate_slug(self):
        slug = generate_slug("video")
        assert slug.startswith("video-")

    def test_validate_slug(self):
        assert validate_slug("my-video") is True
        assert validate_slug("Bad Slug!") is False


class TestAssetStore:
    def test_insert_and_get_with_stage(self):
        aid = insert_asset(type="video", slug="t-video", stage="draft", title="T")
        asset = get_asset_by_slug("t-video")
        assert asset["id"] == aid
        assert asset["stage"] == "draft"
        assert asset["type"] == "video"

    def test_stage_machine_records_history(self):
        aid = insert_asset(type="video", slug="t-stage", stage="draft")
        update_asset_stage(aid, "rendered", "render:done", owner="service")
        update_asset_stage(aid, "published", "publish:video", owner="service")
        assert get_asset_by_slug("t-stage")["stage"] == "published"

    def test_lineage_tree(self):
        parent = insert_asset(type="video", slug="t-root", stage="rendered")
        insert_asset(type="video", slug="t-root-douyin", stage="draft",
                     parent_id=parent, lineage_root=parent)
        child = get_asset_by_slug("t-root-douyin")
        assert sorted(n["slug"] for n in child["lineage"]) == ["t-root", "t-root-douyin"]

    def test_variant_upsert(self):
        aid = insert_asset(type="video", slug="t-var")
        upsert_variant(aid, "douyin", title="抖音版", tags=["AI"])
        upsert_variant(aid, "douyin", title="抖音版2", tags=["AI", "效率"])
        vs = get_variants(aid)
        assert len(vs) == 1
        assert vs[0]["title"] == "抖音版2"
        assert vs[0]["tags"] == ["AI", "效率"]

    def test_distribution_upsert_one_row_per_platform(self):
        aid = insert_asset(type="video", slug="t-dist")
        insert_distribution(aid, "douyin", url="http://a", status="uploaded")
        insert_distribution(aid, "douyin", url="http://b", status="uploaded")
        asset = get_asset_by_slug("t-dist")
        assert len(asset["distribution"]) == 1
        assert asset["distribution"][0]["url"] == "http://b"

    def test_list_and_stats(self):
        insert_asset(type="video", slug="t-l1", stage="rendered")
        insert_asset(type="image", slug="t-l2", stage="draft")
        assert len(list_assets(type="video")) == 1
        stats = get_asset_stats()
        assert stats["total_assets"] == 2
        assert {t["type"] for t in stats["by_type"]} == {"video", "image"}


class TestRegistry:
    def test_list_generators(self):
        video = list_generators("video")["items"]
        assert any(g["name"] == "seedance" for g in video)
        # W6.5：voiceover（Remotion 管线驱动）已退役——视频由渲染面承担
        assert not any(g["name"] == "voiceover" for g in video)

    def test_wave1_chart_doc_registered(self):
        chart = list_generators("chart")["items"]
        assert any(g["name"] == "echarts" and g["driver"] == "render_chart"
                   for g in chart)
        doc = list_generators("doc")["items"]
        assert any(g["name"] == "chromium" and g["driver"] == "render_document"
                   for g in doc)

    def test_dispatch_unknown_raises_with_list(self):
        with pytest.raises(ValueError) as exc:
            dispatch("video", "nonexistent", {})
        assert "seedance" in str(exc.value)


class TestToolSurface:
    def test_all_tools_registered(self):
        """Canonical stdio surface: 23 hosted + 6 publish + 1 maintenance + 32 content-loop = 62, no aliases."""
        import importlib
        main_mod = importlib.import_module("mcp_server.main")

        async def names():
            return sorted(t.name for t in await main_mod.mcp.list_tools())

        tools = asyncio.run(names())
        canonical = [
            "generate_voice", "generate_image", "edit_image", "generate_video_submit",
            "video_job_status", "models_voices", "voiceover_assemble",
            "reference_clips_check", "render_video", "render_still",
            "render_document", "templates_list", "templates_get",
            "assets_list", "assets_get", "assets_stats",
            "registry_list_generators", "registry_describe_generator",
            "source_search", "source_domains",
            "citation_record", "citation_list", "citation_gate", "citation_verify",
            "content_item_create", "content_item_get", "content_item_list",
            "content_item_update", "engagement_collect", "engagement_list",
            "metrics_collect", "metrics_query",
            "engagement_fetch",
            "metrics_fetch",
            "content_sync",
            "content_sync_history",
            "engagement_classify",
            "engagement_draft",
            "engagement_reply",
            "engagement_record",
            "review_submit",
            "inbox_list",
            "content_item_timeline",
            "metric_dictionary",
            "metrics_weekly_review",
            "metrics_scorecard",
            "metrics_trend",
            "metrics_weekly_report",
            "lessons_derive",
            "lessons_list",
            "edit_plan",
            "edit_render",
            "fleet_cadence_contract",
            "fleet_cadence_board",
            "platform_health",
            "platform_health_reset",
        ]
        for expected in canonical:
            assert expected in tools, f"missing tool {expected}"
        # publish plane stays stdio-only
        for pub in ["publish_video", "publish_article", "publish_validate_ready",
                    "publish_get_config", "publish_simulate", "publish_record"]:
            assert pub in tools, f"missing tool {pub}"
        assert len(tools) == 62, tools
        # retired tools + legacy aliases are gone
        for gone in ["orchestrate_brainstorm", "orchestrate_voiceover",
                     "generate_cover", "generate_video",
                     "assets_list_common", "assets_find_logo",
                     "assets_list_compositions", "assets_validate_paths",
                     "assets_get_scene_templates",
                     "create_cover_image", "create_voiceover", "brainstorm_content",
                     "publish_video_to_platforms", "publish_article_to_platforms",
                     "list_all_content", "get_content_details"]:
            assert gone not in tools, f"retired tool still registered: {gone}"



class TestOwnerIsolation:
    def test_insert_defaults_to_service_owner(self):
        aid = insert_asset(type="image", slug="own-default")
        assert get_asset_by_slug("own-default")["owner"] == "service"

    def test_tenant_lists_only_own_assets(self):
        from mcp_server.db import list_assets as la
        insert_asset(type="image", slug="a-owned", owner="alice")
        insert_asset(type="image", slug="b-owned", owner="bob")
        names = {r["slug"] for r in la(owner="alice")}
        assert "a-owned" in names and "b-owned" not in names
        # admin (owner=None) sees both
        assert len(la()) >= 2

    def test_cross_tenant_get_invisible(self):
        from mcp_server.db import get_asset as ga
        aid = insert_asset(type="image", slug="secret", owner="alice")
        assert ga(aid, owner="bob") is None
        assert ga(aid, owner="alice")["id"] == aid
        assert ga(aid)["id"] == aid  # local admin

    def test_stats_scoped_by_owner(self):
        insert_asset(type="image", slug="s1", owner="alice")
        insert_asset(type="video", slug="s2", owner="bob")
        assert get_asset_stats(owner="alice")["total_assets"] == 1
        assert get_asset_stats()["total_assets"] >= 2

    def test_legacy_db_migration_backfills_owner(self, tmp_path):
        import sqlite3
        legacy = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(legacy))
        # Pre-change schema: full column set, no owner column
        conn.execute("""CREATE TABLE assets (
            id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, type TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT 'draft', title TEXT, parent_id TEXT,
            lineage_root TEXT, provider TEXT, file_path TEXT, metadata JSON,
            video_id INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("INSERT INTO assets (id, slug, type) VALUES ('x', 'legacy-row', 'image')")
        conn.commit()
        conn.close()
        init_schema(legacy)
        conn = sqlite3.connect(str(legacy))
        owner, = conn.execute("SELECT owner FROM assets WHERE id='x'").fetchone()
        conn.close()
        assert owner == "service"


class TestCredentials:
    def test_rejects_credential_material_in_params(self):
        from mcp_server.credentials import reject_secrets_in_params
        reject_secrets_in_params({"prompt": "a cat", "slug": "fine"})  # no raise
        with pytest.raises(ValueError):
            fake_ark = "ark-" + "-".join(["0123abcd", "1234", "1234", "1234", "123456789abc"]) + "-xyz"
            reject_secrets_in_params({"prompt": f"key is {fake_ark}"})
        with pytest.raises(ValueError):
            reject_secrets_in_params({"note": "sk-abcdefghijklmnop1234"})

    def test_local_mode_resolves_env_without_vault(self, monkeypatch):
        from mcp_server import credentials as C
        monkeypatch.delenv("VAAS_HOSTED", raising=False)
        monkeypatch.delenv("OPENBAO_ADDR", raising=False)
        assert C.resolve("image") == {"source": "env"}
        assert C.subprocess_env(C.resolve("image"), "image") == {}

    def test_hosted_resolution_pool_then_default(self, monkeypatch):
        from mcp_server import credentials as C
        monkeypatch.setenv("VAAS_HOSTED", "1")
        calls = []
        def fake_vault_get(path):
            calls.append(path)
            if path == "pool/wanxing/image":
                return {"api_key": "ark-pool-key", "base_url": "https://pool.example/v3"}
            return None
        monkeypatch.setattr(C, "_vault_get", fake_vault_get)
        monkeypatch.setattr(C, "_cache", {})
        r = C.resolve("image")
        assert r["source"] == "pool" and r["api_key"] == "ark-pool-key"
        env = C.subprocess_env(r, "image")
        assert env["ARK_API_KEY"] == "ark-pool-key"
        assert env["SEEDREAM_BASE_URL"] == "https://pool.example/v3"
        assert "pool/wanxing/image" in calls

        monkeypatch.setattr(C, "_cache", {})
        def only_default(path):
            return {"api_key": "ark-default"} if path == "service/default/image" else None
        monkeypatch.setattr(C, "_vault_get", only_default)
        assert C.resolve("image")["source"] == "default"

        monkeypatch.setattr(C, "_cache", {})
        monkeypatch.setattr(C, "_vault_get", lambda path: None)
        with pytest.raises(C.CredentialUnavailable):
            C.resolve("image")

    def test_vault_cache_ttl(self, monkeypatch):
        from mcp_server import credentials as C
        monkeypatch.setenv("VAAS_HOSTED", "1")
        hits = []
        def fake_vault_get(path):
            hits.append(1)
            return {"api_key": "k"}
        monkeypatch.setattr(C, "_vault_get", fake_vault_get)
        monkeypatch.setattr(C, "_cache", {})
        C.resolve("image"); C.resolve("image")
        assert len(hits) == 1  # second read served from cache

    def test_hosted_grok_record_injects_grok_env(self, monkeypatch):
        """vault 写 `provider: grok` 必须注入 GROK_* 与 `<KIND>_PROVIDER=grok`。

        2026-11-16 修：这一档此前缺失 ⇒ `subprocess_env` 抛「unsupported provider
        'grok'」。台账把 video.grok 判 active、注册表挂 seedance-grok 全都成立，
        唯独真正注入凭据的这层没有它的档位——部署当刻才炸。判据钉具体键名与值，
        只判「没抛错」的话把 _GROK_ENV 写成空 dict 也全绿。
        """
        from mcp_server import credentials as C
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setattr(C, "_cache", {})
        monkeypatch.setattr(C, "_vault_get", lambda path: {
            "api_key": "sk-group19", "base_url": "https://gw.example/v1",
            "model": "grok-imagine-video", "provider": "grok",
        } if path == "pool/wanxing/video" else None)
        r = C.resolve("video")
        assert r["provider"] == "grok"
        env = C.subprocess_env(r, "video")
        assert env["VIDEO_PROVIDER"] == "grok"
        assert env["GROK_API_KEY"] == "sk-group19"
        assert env["GROK_BASE_URL"] == "https://gw.example/v1"
        assert env["GROK_VIDEO_MODEL"] == "grok-imagine-video"
        # 不能混进 ciyuan 档的名字：那会让桥接器走 _ciyuan_video（被封的组 9 车道）
        assert "CIYUAN_API_KEY" not in env and "VIDEO_MODEL" not in env

    def test_hosted_grok_image_uses_image_model_env(self, monkeypatch):
        """image 的模型要落 GROK_IMAGE_MODEL（桥接器读的是这个名字）。"""
        from mcp_server import credentials as C
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setattr(C, "_cache", {})
        monkeypatch.setattr(C, "_vault_get", lambda path: {
            "api_key": "sk-group19", "model": "grok-imagine-image", "provider": "grok",
        } if path == "pool/wanxing/image" else None)
        env = C.subprocess_env(C.resolve("image"), "image")
        assert env["IMAGE_PROVIDER"] == "grok"
        assert env["GROK_IMAGE_MODEL"] == "grok-imagine-image"
        assert env["GROK_API_KEY"] == "sk-group19"
        assert "GROK_BASE_URL" not in env  # 记录里没 base_url 就不该凭空造一个

    def test_hosted_grok_rejects_unsupported_kind(self, monkeypatch):
        """grok 没有 TTS 档：显式拒绝，不静默落进 volcengine 分支。"""
        from mcp_server import credentials as C
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setattr(C, "_cache", {})
        monkeypatch.setattr(C, "_vault_get", lambda path: {
            "api_key": "sk-group19", "provider": "grok",
        } if path == "pool/wanxing/tts" else None)
        with pytest.raises(C.CredentialUnavailable) as ei:
            C.subprocess_env(C.resolve("tts"), "tts")
        assert "does not serve tts" in str(ei.value)

    def test_hosted_unknown_provider_message_lists_grok(self, monkeypatch):
        """未知档位的报错要列出 grok——否则读的人以为只有两条路。"""
        from mcp_server import credentials as C
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setattr(C, "_cache", {})
        monkeypatch.setattr(C, "_vault_get", lambda path: {
            "api_key": "sk-x", "provider": "bogus",
        } if path == "pool/wanxing/image" else None)
        with pytest.raises(C.CredentialUnavailable) as ei:
            C.subprocess_env(C.resolve("image"), "image")
        assert "unsupported provider 'bogus'" in str(ei.value)
        assert "grok" in str(ei.value)


class TestGenerationJobs:
    def test_job_lifecycle_and_owner_scoping(self):
        from mcp_server.db import insert_job, get_job, update_job, insert_asset
        asset_id = insert_asset(type="video", slug="job-asset", owner="alice")
        job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-1", slug="j1")
        assert get_job(job_id)["status"] == "running"
        assert get_job(job_id, owner="bob") is None
        update_job(job_id, status="succeeded", asset_id=asset_id)
        assert get_job(job_id, owner="alice")["asset_id"] == asset_id

    def test_stale_jobs_expire(self):
        import datetime
        from mcp_server.db import insert_job, get_job, expire_stale_jobs
        job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-2",
                            ttl_hours=0)
        future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
        assert expire_stale_jobs(now=future) >= 1
        assert get_job(job_id)["status"] == "expired"


    def test_video_submit_creates_running_job(self, monkeypatch, tmp_path):
        from mcp_server.generators import video as vmod
        from mcp_server.db import get_job
        def fake_run_bridge(cmd, ctx):
            assert "--async" in cmd
            return __import__("json").dumps({
                "ok": True, "status": "submitted", "task_id": "prov-77",
                "model": "doubao-seedance-2.0",
            })
        monkeypatch.setattr(vmod, "run_bridge", fake_run_bridge)
        result = vmod.submit(prompt="city timelapse", slug="sub1")
        assert result["status"] == "running" and result["provider_task_id"] == "prov-77"
        job = get_job(result["job_id"], owner="service")
        assert job and job["kind"] == "video"

    def test_video_poll_success_creates_owned_asset(self, monkeypatch, tmp_path):
        from mcp_server.db import insert_job
        from mcp_server.generators import video as vmod
        import mcp_server.db.database as database
        job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-3", slug="pollwin")
        # fake the artifact file so the asset records a real relative path
        dl = database.DB_PATH.parent  # throwaway tree
        def fake_run_bridge(cmd, ctx):
            assert "--status" in cmd and "tid-3" in cmd
            out = tmp_path / "pollwin.mp4"
            out.write_bytes(b"vv")
            return __import__("json").dumps({
                "ok": True, "status": "succeeded", "local_path": str(out),
                "video_url": "https://cdn.example/v.mp4",
            })
        monkeypatch.setattr(vmod, "run_bridge", fake_run_bridge)
        monkeypatch.setattr(vmod, "ensure_directory_rel", lambda *a, **k: tmp_path)
        monkeypatch.setattr(vmod, "_probe_video_seconds", lambda p: 3.0)
        view = vmod.poll(job_id, owner="alice")
        assert view["status"] == "succeeded" and view["asset_id"]
        from mcp_server.db import get_asset
        assert get_asset(view["asset_id"], owner="alice")["owner"] == "alice"
        assert get_asset(view["asset_id"], owner="bob") is None

    def test_video_poll_cross_tenant_invisible(self):
        from mcp_server.db import insert_job
        from mcp_server.generators import video as vmod
        job_id = insert_job(owner="alice", kind="video", provider_task_id="tid-4")
        with pytest.raises(ValueError):
            vmod.poll(job_id, owner="bob")


class TestUsageMetering:
    def test_record_and_aggregate(self):
        from mcp_server.db import record_usage, usage_summary
        record_usage("alice", "generate_image", "volcengine", "m1", 2, "image", "pool")
        record_usage("alice", "generate_image", "volcengine", "m1", 3, "image", "pool")
        record_usage("alice", "generate_voice", "volcengine", "m2", 100, "char", "default")
        rows = {(r["tool"], r["credential_source"]): r for r in usage_summary(owner="alice")}
        assert rows[("generate_image", "pool")]["calls"] == 2
        assert rows[("generate_image", "pool")]["units"] == 5
        assert rows[("generate_voice", "default")]["units"] == 100
        assert usage_summary(owner="bob") == []

    def test_usage_report_pricing(self, monkeypatch, tmp_path):
        import importlib
        from starlette.testclient import TestClient
        pricing = tmp_path / "pricing.json"
        pricing.write_text('{"currency": "CNY", "generate_image": {"image": 0.5}}')
        monkeypatch.setenv("VAAS_PRICING_FILE", str(pricing))
        main_mod = importlib.import_module("mcp_server.main")
        client = TestClient(main_mod.mcp.http_app())
        resp = client.get("/usage/summary")
        assert resp.status_code == 200
        body = resp.json()
        assert body["currency"] == "CNY"
        assert isinstance(body["items"], list)

    def test_usage_report_pricing_render_plane(self, monkeypatch, tmp_path):
        """W7.2: render_video/render_still/render_document rows are priced via
        the new keys. Non-zero rates prove the _price lookup hits the table
        instead of falling through to the 0.0 default."""
        import importlib
        from starlette.testclient import TestClient
        pricing = tmp_path / "pricing.json"
        pricing.write_text(
            '{"currency": "CNY",'
            ' "render_video": {"second": 0.5},'
            ' "render_still": {"image": 0.2},'
            ' "render_document": {"doc": 1.0}}')
        monkeypatch.setenv("VAAS_PRICING_FILE", str(pricing))
        from mcp_server.db import record_usage
        record_usage("alice", "render_video", "local", "playwright+ffmpeg",
                     3.5, "second", "local")
        record_usage("alice", "render_still", "local", "chromium",
                     1, "image", "local")
        record_usage("alice", "render_document", "local", "chromium+print",
                     2, "doc", "local")
        main_mod = importlib.import_module("mcp_server.main")
        client = TestClient(main_mod.mcp.http_app())
        body = client.get("/usage/summary").json()
        rows = {(r["tool"], r["unit_type"]): r for r in body["items"]}
        assert rows[("render_video", "second")]["units"] == 3.5
        assert rows[("render_video", "second")]["amount"] == 1.75
        assert rows[("render_still", "image")]["units"] == 1
        assert rows[("render_still", "image")]["amount"] == 0.2
        assert rows[("render_document", "doc")]["units"] == 2
        assert rows[("render_document", "doc")]["amount"] == 2.0
        assert body["total_amount"] == 3.95

    def test_pricing_example_covers_recorded_render_units(self, monkeypatch, tmp_path):
        """pricing.example.json must carry every unit spelling the code records
        for the render plane (render_video second|render, render_still
        image|render, render_document doc|render). Bump its 0.0 rates to 1.0
        so a hit is observable, then price rows exactly as the server does."""
        import importlib
        import json as _json
        from starlette.testclient import TestClient
        example = Path(__file__).resolve().parent.parent / "pricing.example.json"
        table = _json.loads(example.read_text(encoding="utf-8"))
        # target 口径 keys present (0.0 计价, second/image/doc)
        assert table["render_video"] == {"second": 0.0, "render": 0.0}
        assert table["render_still"] == {"image": 0.0, "render": 0.0}
        assert table["render_document"] == {"doc": 0.0, "render": 0.0}
        for rates in table.values():
            if isinstance(rates, dict):
                for unit in rates:
                    rates[unit] = 1.0
        pricing = tmp_path / "pricing.json"
        pricing.write_text(_json.dumps(table))
        monkeypatch.setenv("VAAS_PRICING_FILE", str(pricing))
        from mcp_server.db import record_usage
        # production spellings: storyboard=second, type-mode video/still/doc=render
        record_usage("alice", "render_video", "local", "playwright+ffmpeg",
                     3.5, "second", "local")
        record_usage("alice", "render_video", "local", "fd-vaas-video-creator",
                     1, "render", "env")
        record_usage("alice", "render_still", "local", "chromium",
                     1, "render", "local")
        record_usage("alice", "render_document", "local", "chromium+print",
                     1, "render", "local")
        main_mod = importlib.import_module("mcp_server.main")
        client = TestClient(main_mod.mcp.http_app())
        body = client.get("/usage/summary").json()
        assert body["currency"] == "CNY"
        for row in body["items"]:
            assert row["amount"] == row["units"]  # rate 1.0 -> hit, not default 0.0
        assert body["total_amount"] == 6.5


class TestSignedDownloads:
    def test_sign_verify_roundtrip(self, monkeypatch):
        from mcp_server import hosting as H
        monkeypatch.setattr(H, "_download_hmac_key", lambda: b"k" * 8)
        signed = H.sign_download("asset-1", "alice", ttl=60)
        assert H.verify_download("asset-1", "alice", signed["exp"], signed["signature"])
        assert not H.verify_download("asset-1", "bob", signed["exp"], signed["signature"])
        assert not H.verify_download("asset-1", "alice", signed["exp"] - 120, signed["signature"])
        assert not H.verify_download("asset-1", "alice", signed["exp"], "deadbeef")

    def test_download_route(self, monkeypatch, tmp_path):
        import importlib
        from starlette.testclient import TestClient
        from mcp_server import hosting as H
        monkeypatch.setattr(H, "_download_hmac_key", lambda: b"k" * 8)
        main_mod = importlib.import_module("mcp_server.main")
        fake_asset = {"id": "asset-9", "owner": "alice", "file_path": "images/sl/ok.jpg"}
        monkeypatch.setattr(main_mod, "get_asset", lambda aid, owner=None: fake_asset)
        client = TestClient(main_mod.mcp.http_app())
        # missing/invalid signature -> 403
        assert client.get("/download/asset-9", params={"owner": "alice", "exp": 1, "signature": "x"}).status_code == 403
        # valid signature but file missing -> 404 (signature IS the credential;
        # hosted bearer is deliberately not required on this route — design D19)
        signed = H.sign_download("asset-9", "alice", ttl=60)
        r = client.get("/download/asset-9", params=signed)
        assert r.status_code == 404



class TestGeneratorLocalRegression:
    def test_image_generate_local_flow(self, monkeypatch, tmp_path):
        """Local mode: bridge gets no env overlay, row lands with service owner."""
        from mcp_server.generators import image as imod
        from mcp_server.db import get_asset, usage_summary
        captured = {}
        def fake_run_bridge(cmd, ctx):
            captured["env"] = ctx["env"]
            out = tmp_path / "img.jpg"
            out.write_bytes(b"ii")
            return __import__("json").dumps({
                "model": "doubao-seedream-5.0-lite",
                "images": [{"local_path": str(out)}],
            })
        monkeypatch.setattr(imod, "run_bridge", fake_run_bridge)
        monkeypatch.setattr(imod, "ensure_directory_rel", lambda *a, **k: tmp_path)
        result = imod.generate(prompt="a cat", slug="cat-pic")
        assert captured["env"] == {}  # local mode injects nothing
        asset = get_asset(result["id"])
        assert asset["owner"] == "service"
        rows = usage_summary(owner="service")
        assert any(r["tool"] == "generate_image" and r["unit_type"] == "image" for r in rows)
        assert result["credential_source"] == "env"

    def test_image_generate_rejects_key_in_prompt(self):
        from mcp_server.generators import image as imod
        with pytest.raises(ValueError):
            imod.generate(prompt="use key sk-abcdefghijklmnop1234")


class TestHostedIdentity:
    def _fake_request(self, headers):
        class R:
            def __init__(self, h):
                self.headers = h
        return R(headers)

    def test_hosted_owner_with_bearer_and_header(self, monkeypatch):
        from mcp_server import hosting as H
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setenv("VAAS_BEARER_TOKEN", "svc-tok")
        monkeypatch.setattr(H, "_request",
                            lambda: self._fake_request({"authorization": "Bearer svc-tok",
                                                        "x-forwarded-user": "alice"}))
        assert H.current_owner() == "alice"

    def test_hosted_owner_rejects_bad_bearer(self, monkeypatch):
        from mcp_server import hosting as H
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setenv("VAAS_BEARER_TOKEN", "svc-tok")
        monkeypatch.setattr(H, "_request",
                            lambda: self._fake_request({"authorization": "Bearer wrong",
                                                        "x-forwarded-user": "alice"}))
        with pytest.raises(H.IdentityRequired):
            H.current_owner()

    def test_hosted_owner_rejects_missing_sub(self, monkeypatch):
        from mcp_server import hosting as H
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setenv("VAAS_BEARER_TOKEN", "svc-tok")
        monkeypatch.setattr(H, "_request",
                            lambda: self._fake_request({"authorization": "Bearer svc-tok"}))
        with pytest.raises(H.IdentityRequired):
            H.current_owner()

    def test_hosted_tool_surface_excludes_publish(self):
        """Hosted mode must not register publish plane or sync video (subprocess reload)."""
        import subprocess, sys, os
        code = (
            "import sys; sys.path.insert(0, '.');"
            "import importlib;"
            "M = importlib.import_module('mcp_server.main');"
            "import asyncio;"
            "tools = asyncio.run(M.mcp.list_tools());"
            "names = {t.name for t in tools};"
            "assert not any(n.startswith('publish') for n in names), names;"
            "assert 'generate_video' not in names, names;"
            "assert 'generate_video_submit' in names and 'video_job_status' in names;"
            "print('HOSTED_SURFACE_OK')"
        )
        env = {**os.environ, "VAAS_HOSTED": "1"}
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env=env, cwd=str(Path(__file__).parent.parent))
        assert out.returncode == 0, out.stderr
        assert "HOSTED_SURFACE_OK" in out.stdout


class TestArtifactGC:
    def test_gc_removes_only_expired_rendered(self, monkeypatch):
        import time, importlib
        from mcp_server.db import get_connection, insert_asset, get_asset, get_asset_by_slug
        import mcp_server.db.database as database
        main_mod = importlib.import_module("mcp_server.main")

        old_id = insert_asset(type="image", slug="gc-old", stage="rendered")
        keep_id = insert_asset(type="image", slug="gc-new", stage="rendered")
        dist_id = insert_asset(type="image", slug="gc-dist", stage="rendered")
        conn = get_connection()
        old_stamp = "2020-01-01T00:00:00+00:00"
        conn.execute("UPDATE assets SET created_at = ? WHERE id = ?", (old_stamp, old_id))
        conn.execute(
            "INSERT INTO distribution (asset_id, platform, status) VALUES (?, 'weixin', 'uploaded')",
            (dist_id,))
        conn.commit()
        conn.close()

        now = time.mktime(time.strptime("2020", "%Y")) + 40 * 86400
        removed = main_mod.gc_expired_artifacts(now=now, ttl_days=30)
        assert removed >= 1
        assert get_asset(old_id) is None
        assert get_asset(keep_id) is not None          # recent stays
        assert get_asset(dist_id) is not None          # distributed stays


class TestAssetsSignedUrl:
    def test_assets_get_hosted_carries_download_url(self, monkeypatch):
        """Hosted assets_get attaches a fresh signed URL for pull-from-cloud.

        (fix-hosted-generation-correctness) base URL comes ONLY from
        VAAS_PUBLIC_URL — never the request host (internal host:port leak).
        """
        import importlib
        from mcp_server import hosting as H
        monkeypatch.setenv("VAAS_HOSTED", "1")
        monkeypatch.setenv("VAAS_BEARER_TOKEN", "t")
        monkeypatch.setenv("VAAS_PUBLIC_URL", "http://vaas:30950")
        monkeypatch.setattr(H, "_request",
                            lambda: type("R", (), {"base_url": "http://internal-node:30950/",
                                                   "headers": {"x-forwarded-user": "alice"}})())
        monkeypatch.setattr(H, "_download_hmac_key", lambda: b"k" * 8)
        monkeypatch.setattr(H, "_bearer_ok", lambda request: True)
        import mcp_server.tools.assets as amod
        monkeypatch.setattr(amod, "_skill_get_asset",
                            lambda id=None, slug=None, owner=None:
                            {"id": "a-1", "owner": "alice", "type": "image",
                             "file_path": "images/x/x.jpg"})
        monkeypatch.setattr(H, "current_owner", lambda: "alice")
        out = amod.assets_get(id="a-1")
        assert out["download_url"].startswith("http://vaas:30950/download/a-1?")
        # unset public base: no URL attached, request host must NOT leak
        monkeypatch.delenv("VAAS_PUBLIC_URL")
        out3 = amod.assets_get(id="a-1")
        assert "download_url" not in out3
        # local mode (hosted off): no url attached
        monkeypatch.setenv("VAAS_HOSTED", "")
        out2 = amod.assets_get(id="a-1")
        assert "download_url" not in out2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class TestCaasDelivery:
    """CaaS delivery columns on `distribution` (openspec: add-caas-delivery-contract).

    The table was platform-keyed and had never held a real row. The CaaS change
    makes a delivery name a RECIPIENT too, without changing what a legacy row
    means: `recipient IS NULL` is still "the platform broadcast".
    """

    def test_legacy_call_is_unchanged(self, isolated_db):
        aid = insert_asset(type="video", slug="t-caas-legacy")
        insert_distribution(aid, "douyin", url="http://a", status="uploaded")
        insert_distribution(aid, "douyin", url="http://b", status="uploaded")
        asset = get_asset_by_slug("t-caas-legacy")
        assert len(asset["distribution"]) == 1, "one row per (asset, platform) for the legacy null-recipient case"
        assert asset["distribution"][0]["url"] == "http://b"

    def test_two_recipients_on_one_platform_get_independent_receipts(self, isolated_db):
        aid = insert_asset(type="video", slug="t-caas-two")
        insert_distribution(aid, "douyin", url="http://broadcast", status="uploaded",
                            ack_declared="delivered", ack_actual="delivered")
        insert_distribution(aid, "douyin", recipient="seat_9", url="http://direct", status="uploaded",
                            ack_declared="read", ack_actual="delivered", downgraded=True)

        conn = database.get_connection()
        rows = list(conn.execute(
            "SELECT platform, recipient, ack_declared, ack_actual, downgraded FROM distribution "
            "WHERE asset_id = ? ORDER BY id", (aid,)))
        conn.close()
        assert len(rows) == 2, "the same content reached a platform broadcast AND a named recipient"
        assert rows[0]["recipient"] is None
        assert rows[1]["recipient"] == "seat_9"
        assert rows[1]["downgraded"] == 1, "declared read but proved delivered must be recorded as degraded"

    def test_delivery_is_idempotent_per_recipient(self, isolated_db):
        aid = insert_asset(type="video", slug="t-caas-idem")
        insert_distribution(aid, "weixin", recipient="seat_1", url="http://x", status="uploaded",
                            idem_key="k-1")
        insert_distribution(aid, "weixin", recipient="seat_1", url="http://x", status="uploaded",
                            idem_key="k-1")
        conn = database.get_connection()
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM distribution WHERE asset_id = ? AND recipient = 'seat_1'",
            (aid,)).fetchone()["n"]
        conn.close()
        assert n == 1, "the same delivery to the same recipient does not duplicate"

    def test_migration_is_idempotent_and_preserves_legacy_rows(self, tmp_path):
        """A pre-CaaS database migrates in place: columns added, old row kept, old index dropped."""
        import sqlite3

        db = tmp_path / "legacy.db"
        c = sqlite3.connect(db)
        c.executescript(
            """
            CREATE TABLE assets (id TEXT PRIMARY KEY, type TEXT, slug TEXT, stage TEXT,
              parent_id TEXT, lineage_root TEXT, provider TEXT, file_path TEXT, metadata JSON,
              video_id INTEGER, created_at TEXT, updated_at TEXT);
            CREATE TABLE distribution (id INTEGER PRIMARY KEY AUTOINCREMENT, asset_id TEXT NOT NULL,
              video_id INTEGER, platform TEXT NOT NULL, url TEXT, status TEXT DEFAULT 'pending',
              error_message TEXT, published_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE UNIQUE INDEX uq_distribution_asset_platform ON distribution(asset_id, platform);
            INSERT INTO distribution (asset_id, platform, status) VALUES ('a1', 'weixin', 'uploaded');
            """
        )
        c.commit()
        c.close()

        init_schema(db)
        init_schema(db)  # idempotent: a restart must not error

        c = sqlite3.connect(db)
        cols = [r[1] for r in c.execute("PRAGMA table_info(distribution)")]
        idx = [r[1] for r in c.execute("PRAGMA index_list(distribution)")]
        row = c.execute("SELECT recipient, downgraded FROM distribution").fetchone()
        c.close()
        for new_col in ("recipient", "ack_declared", "ack_actual", "downgraded", "idem_key"):
            assert new_col in cols
        assert "uq_distribution_asset_platform" not in idx, "the old 2-column unique index must go"
        assert "uq_distribution_asset_platform_recipient" in idx
        assert row[0] is None and row[1] == 0, "the legacy row keeps its broadcast meaning"


class TestCaasEnvelope:
    """The VAAS reader of the CaaS authority (openspec: add-caas-delivery-contract)."""

    def test_forms_and_version(self):
        from mcp_server import caas

        assert isinstance(caas.version(), int)
        assert set(caas.forms()) == {"text", "chart", "file", "asset", "link"}

    def test_resolve_form_and_recipient_veto(self):
        from mcp_server import caas

        assert caas.resolve_form(["chart", "asset"], caas.caps_for("a2a-slug")) == "asset"
        assert caas.resolve_form(["chart"], caas.caps_for("a2a-slug")) is None

    def test_ack_alias_and_downgrade(self):
        from mcp_server import caas

        assert caas.canonical_ack("read") == "consumed"
        p = caas.ack_projection(ack_declared="read", ack_actual="delivered")
        assert p.state == "delivered" and p.downgraded is True
        ok = caas.ack_projection(ack_declared="delivered", ack_actual="consumed")
        assert ok.downgraded is False

    def test_validate_envelope_names_missing(self):
        from mcp_server import caas

        r = caas.validate_envelope({})
        assert r.ok is False
        assert set(r.missing) == {"to", "forms", "ack", "correlation.idem"}
        ok = caas.validate_envelope(
            {"to": {"seatId": "s1"}, "forms": ["chart"], "ack": "delivered", "correlation": {"idem": "k"}}
        )
        assert ok.ok is True

    def test_copy_is_byte_identical_to_authority(self):
        import hashlib
        from pathlib import Path

        from mcp_server import caas

        copy = Path(caas.__file__).with_name("caas-forms.json")
        authority = Path(__file__).parents[3] / "openspec" / "changes" / "add-caas-delivery-contract" / "caas-forms.json"
        if not authority.exists():
            pytest.skip("authority file not present in this checkout")
        sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
        assert sha(copy) == sha(authority), "caas-forms.json 副本与权威文件不一致"


class TestGcForeignKeySafety:
    """GC 不能因外键引用而删掉被引用的 asset，也不能因此崩掉进程。

    2026-11-18 生产事故：asset（2026-10-16）跨过 TTL 后被 GC 选中，但它还被
    `generation_jobs` 引用 → `FOREIGN KEY constraint failed` → 启动即崩、无限重启。
    旧查询只排除了 `distribution`，漏了其它引用表；且「先删文件后删行」的顺序
    会让被外键挡住的那次删除留下一行指向已消失目录的 asset。
    """

    def test_referenced_asset_is_kept_and_gc_does_not_raise(self, isolated_db):
        from mcp_server.db import get_connection
        from mcp_server.main import gc_expired_artifacts

        conn = get_connection()
        # 一个「很老」的 rendered asset
        conn.execute(
            "INSERT INTO assets (id, type, slug, stage, created_at, updated_at) "
            "VALUES ('old-asset', 'video', 'old', 'rendered', '2020-01-01T00:00:00+00:00', '2020-01-01T00:00:00+00:00')"
        )
        # 一个同样老、但无人引用的 asset（应被删）
        conn.execute(
            "INSERT INTO assets (id, type, slug, stage, created_at, updated_at) "
            "VALUES ('free-asset', 'video', 'free', 'rendered', '2020-01-01T00:00:00+00:00', '2020-01-01T00:00:00+00:00')"
        )
        # generation_jobs 引用 old-asset（外键）
        conn.execute(
            "INSERT INTO generation_jobs (id, owner, kind, asset_id, status, created_at, expires_at) "
            "VALUES ('job-1', 'test', 'video', 'old-asset', 'succeeded', "
            "'2020-01-01T00:00:00+00:00', '2030-01-01T00:00:00+00:00')"
        )
        conn.commit()
        conn.close()

        # 关键断言 1：不抛
        removed = gc_expired_artifacts(ttl_days=1)

        conn = get_connection()
        ids = {r["id"] for r in conn.execute("SELECT id FROM assets")}
        conn.close()
        # 关键断言 2：被引用的留下，无人引用的删掉
        assert "old-asset" in ids, "referenced asset must survive"
        assert "free-asset" not in ids, "unreferenced old asset must be collected"
        assert removed == 1


class TestPublishRecordCaas:
    """publish_record 携带 CaaS 投递维度（openspec: add-caas-delivery-contract）。"""

    def test_legacy_call_writes_platform_broadcast_row(self, isolated_db):
        from mcp_server.db import get_connection, insert_asset
        from mcp_server.tools.publish import publish_record

        insert_asset(type="article", slug="legacy-article")
        publish_record("legacy-article", platform="weixin", url="http://x", status="uploaded")
        conn = get_connection()
        row = conn.execute(
            "SELECT recipient, ack_declared, ack_actual, downgraded FROM distribution"
        ).fetchone()
        conn.close()
        assert row["recipient"] is None, "no recipient = the platform broadcast, as before"
        assert row["ack_declared"] is None and row["ack_actual"] is None

    def test_targeted_delivery_records_its_own_receipt(self, isolated_db):
        from mcp_server.db import get_connection, insert_asset
        from mcp_server.tools.publish import publish_record

        insert_asset(type="article", slug="targeted-article")
        out = publish_record(
            "targeted-article", platform="weixin", url="http://y", status="uploaded",
            recipient="seat_1", ack_declared="read", ack_actual="delivered",
            idem_key="idem-1",
        )
        assert out["receipt"]["state"] == "delivered"
        assert out["receipt"]["downgraded"] is True

        conn = get_connection()
        row = conn.execute(
            "SELECT recipient, ack_declared, ack_actual, downgraded, idem_key FROM distribution"
        ).fetchone()
        conn.close()
        assert row["recipient"] == "seat_1"
        assert row["ack_declared"] == "read"
        assert row["ack_actual"] == "delivered"
        assert row["downgraded"] == 1
        assert row["idem_key"] == "idem-1"

    def test_downgrade_is_derived_not_caller_asserted(self, isolated_db):
        """声明 read 却只能证明 delivered → 必须 downgraded，调用方无从覆盖。"""
        from mcp_server.db import get_connection, insert_asset
        from mcp_server.tools.publish import publish_record

        insert_asset(type="article", slug="derive-article")
        # 即便调用方声称已达 consumed，只要 ack_actual 是 delivered 就必须降级
        publish_record(
            "derive-article", platform="weixin", status="uploaded",
            recipient="seat_2", ack_declared="read", ack_actual="delivered",
        )
        conn = get_connection()
        row = conn.execute("SELECT downgraded FROM distribution").fetchone()
        conn.close()
        assert row["downgraded"] == 1

    def test_broadcast_and_targeted_coexist_on_one_platform(self, isolated_db):
        from mcp_server.db import get_connection, insert_asset
        from mcp_server.tools.publish import publish_record

        insert_asset(type="article", slug="both-article")
        publish_record("both-article", platform="weixin", url="http://b", status="uploaded")
        publish_record("both-article", platform="weixin", url="http://t", status="uploaded",
                       recipient="seat_3")
        conn = get_connection()
        n = conn.execute("SELECT COUNT(*) AS n FROM distribution").fetchone()["n"]
        conn.close()
        assert n == 2, "same asset+platform, one broadcast + one targeted = two rows"
