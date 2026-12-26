"""
Hosted tool-surface probes (W6.3, add-presentation-plane).

FastMCP in-memory client against mcp_server.main, executed in fresh
subprocesses: tool registration is import-time (main.py registers
CANONICAL_TOOLS filtered by is_hosted() when the module loads), so flipping
VAAS_HOSTED inside this pytest process cannot re-register the surface — a
subprocess per state is the reliable isolation.

  stdio  (default)            → 62 tools: 23 hosted + 6 publish + 1 maintenance
                                + 32 content-loop (local ledger/collection, stdio-only)
  hosted (VAAS_HOSTED=1)      → 23 tools; publish_* gone, content-loop 32 gone,
                                orchestrate_*/legacy aliases gone,
                                reference_clips_check (maintenance, global ref
                                assets) gone, and a publish_video tool call is
                                rejected (Unknown tool — nothing executes).
"""

import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent

# ─── Canonical surface (mirrors main.py CANONICAL_TOOLS) ───────────────────

HOSTED_TOOLS = [
    "generate_voice", "generate_image", "edit_image", "generate_video_submit",
    "video_job_status", "models_voices", "voiceover_assemble",
    "render_video", "render_still", "render_document",
    "templates_list", "templates_get",
    "assets_list", "assets_get", "assets_stats",
    "registry_list_generators", "registry_describe_generator",
    # source lane (strengthen-caas-serious-text): hosted, deterministic, metered
    "source_search", "source_domains",
    # citation store + draft gate: hosted, deterministic
    "citation_record", "citation_list", "citation_gate", "citation_verify",
]
PUBLISH_TOOLS = [
    "publish_video", "publish_article", "publish_validate_ready",
    "publish_get_config", "publish_simulate", "publish_record",
]
# add-video-content-loop (M1): local content ledger + engagement/metrics collection
CONTENT_LOOP_TOOLS = [
    "content_item_create", "content_item_get", "content_item_list", "content_item_update",
    "engagement_collect", "engagement_list", "metrics_collect", "metrics_query", "engagement_fetch", "metrics_fetch", "engagement_classify", "engagement_draft", "engagement_reply", "engagement_record", "review_submit", "inbox_list", "content_item_timeline", "metric_dictionary", "metrics_weekly_review", "metrics_scorecard", "metrics_trend", "metrics_weekly_report", "lessons_derive", "lessons_list", "edit_plan", "edit_render", "fleet_cadence_contract", "fleet_cadence_board", "platform_health", "platform_health_reset", "content_sync", "content_sync_history",]
STDIO_TOOLS = (HOSTED_TOOLS + PUBLISH_TOOLS + ["reference_clips_check"]
               + CONTENT_LOOP_TOOLS)

# Retired in Wave1 and must never resurface (legacy aliases included).
RETIRED_TOOLS = [
    "orchestrate_brainstorm", "orchestrate_voiceover",
    "generate_cover", "generate_video",
    "assets_list_common", "assets_find_logo", "assets_list_compositions",
    "assets_validate_paths", "assets_get_scene_templates",
    "create_cover_image", "create_voiceover", "brainstorm_content",
    "publish_video_to_platforms", "publish_article_to_platforms",
    "list_all_content", "get_content_details",
]

# Runs inside a fresh python process: registers the surface under the ambient
# env, then interrogates it with the FastMCP in-memory client. With
# VAAS_PROBE_CALL_PUBLISH=1 it also attempts a publish_video call and records
# how the server rejected (or accepted — a leak) it.
_PROBE_SRC = """\
import asyncio, importlib, json, os, sys
sys.path.insert(0, ".")
M = importlib.import_module("mcp_server.main")
from fastmcp import Client

async def probe():
    async with Client(M.mcp) as client:
        tools = await client.list_tools()
        out = {"names": sorted(t.name for t in tools)}
        if os.getenv("VAAS_PROBE_CALL_PUBLISH") == "1":
            try:
                await client.call_tool("publish_video", {"slug": "surface-probe"})
                out["publish_call"] = "accepted"  # leak: tool reachable in hosted mode
            except Exception as e:
                out["publish_call"] = f"{type(e).__name__}: {e}"
        return out

print(json.dumps(asyncio.run(probe())))
"""


@functools.lru_cache(maxsize=None)
def _probe(hosted: bool, call_publish: bool) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "VAAS_HOSTED"}
    if hosted:
        env["VAAS_HOSTED"] = "1"
        env["VAAS_TRANSPORT"] = "http"
    if call_publish:
        env["VAAS_PROBE_CALL_PUBLISH"] = "1"
    out = subprocess.run(
        [sys.executable, "-c", _PROBE_SRC],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=180,
    )
    assert out.returncode == 0, f"probe subprocess failed:\n{out.stderr}"
    return json.loads(out.stdout.strip().splitlines()[-1])


class TestStdioSurface:
    """Default mode: full 62-tool surface, publish plane + content-loop included."""

    def test_stdio_surface_is_62_exact(self):
        names = _probe(hosted=False, call_publish=False)["names"]
        assert sorted(names) == sorted(STDIO_TOOLS), names
        assert len(names) == 62
        for tool in CONTENT_LOOP_TOOLS:
            assert tool in names, f"missing content-loop tool {tool}"
        for gone in RETIRED_TOOLS:
            assert gone not in names, f"retired tool still registered: {gone}"


class TestHostedSurface:
    """VAAS_HOSTED=1 / VAAS_TRANSPORT=http: 23 hosted tools, publish plane gone."""

    @pytest.fixture(scope="class")
    def hosted_names(self):
        return _probe(hosted=True, call_publish=False)["names"]

    def test_hosted_surface_is_23_exact(self, hosted_names):
        assert sorted(hosted_names) == sorted(HOSTED_TOOLS), hosted_names
        assert len(hosted_names) == 23

    def test_publish_plane_not_registered(self, hosted_names):
        leaked = [n for n in hosted_names if n.startswith("publish")]
        assert leaked == [], f"publish tools leaked into hosted surface: {leaked}"

    def test_content_loop_tools_not_registered(self, hosted_names):
        leaked = [n for n in hosted_names if n in CONTENT_LOOP_TOOLS]
        assert leaked == [], f"content-loop tools leaked into hosted surface: {leaked}"

    def test_retired_tools_and_aliases_gone(self, hosted_names):
        for gone in RETIRED_TOOLS:
            assert gone not in hosted_names, f"retired tool still registered: {gone}"

    def test_render_and_templates_planes_present(self, hosted_names):
        for expected in ["render_video", "render_still", "render_document",
                         "templates_list", "templates_get"]:
            assert expected in hosted_names, f"missing tool {expected}"


class TestHostedCallRejection:
    def test_publish_video_call_rejected(self):
        """Not listed AND not callable: the call is refused, nothing executes."""
        out = _probe(hosted=True, call_publish=True)
        rejection = out["publish_call"]
        assert rejection != "accepted", "publish_video is callable in hosted mode"
        assert "publish_video" in rejection, rejection


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
