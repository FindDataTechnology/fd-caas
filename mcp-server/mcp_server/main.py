"""
VAAS MCP Server — unified material generation, management, and publishing.

Single MCP server exposing namespaced tools:
  generate_*    voice/image generation + async video submit/status (via registry)
  render_*      presentation render plane: video (storyboard/type),
                still (cover/chart/graphic), document (pdf/longimage)
  templates_*   presentation template discovery (video/cover/doc)
  models_voices / voiceover_assemble / reference_clips_check
                voice lane truth table + long-form assembly + ref clips
  publish_*     multi-platform publish + validate/config/simulate/record
  assets_*      material store queries (+ brand asset tree via assets_get kind)
  registry_*    generation method discovery
  content_item_* / engagement_* / metrics_*
                video content loop local ledger + collection (stdio-only, M1)

Wave1 (add-presentation-plane): orchestrate_*/generate_cover/generate_video(同步)/
Remotion discovery 工具与全部 legacy aliases 已退役；generate_cover 保留为
render_still(kind="cover") 的内部实现入口。

Transport:
  stdio (default) — full tool surface, local single-user mode.
  http  (VAAS_TRANSPORT=http, VAAS_HOSTED=1) — hosted tenant mode: publish
        plane excluded (workspace ADR-0004), owner-scoped assets, signed
        download + usage endpoints under the service bearer.
"""

import json
import logging
import os
import threading
import time

log = logging.getLogger("vaas.main")

from fastmcp import FastMCP
from starlette.responses import JSONResponse
from starlette.requests import Request

from .db import (
    ensure_db_exists, get_asset, usage_summary, expire_stale_jobs,
)
from .hosting import (
    current_owner, is_hosted, service_auth_ok, verify_download, SERVICE_OWNER,
)
from .tools.generate import (
    generate_voice, generate_image, edit_image, generate_video_submit, video_job_status,
    models_voices, voiceover_assemble, reference_clips_check,
)
from .tools.render import render_video, render_still, render_document
from .tools.templates import templates_list, templates_get
from .tools.publish import (
    publish_video, publish_article,
    publish_validate_ready, publish_get_config, publish_simulate, publish_record,
)
from .tools.assets import assets_list, assets_get, assets_stats
from .tools.registry_tools import registry_list_generators, registry_describe_generator
from .tools.source import source_search, source_domains
from .tools.citations import citation_record, citation_list, citation_gate, citation_verify
from .tools.content_loop import (
    content_item_create, content_item_get, content_item_list, content_item_update,
    engagement_collect, engagement_list, metrics_collect, metrics_query,
    engagement_fetch, metrics_fetch,
    content_sync, content_sync_history,
    engagement_classify, engagement_draft, engagement_reply, engagement_record,
    review_submit,
    inbox_list,
    content_item_timeline,
    metric_dictionary,
    metrics_weekly_review,
    metrics_scorecard,
    metrics_trend,
    metrics_weekly_report,
    lessons_derive,
    lessons_list,
    fleet_cadence_contract, fleet_cadence_board,
    platform_health, platform_health_reset,
)
from .tools.edit import edit_plan, edit_render

mcp = FastMCP("VAAS")

# ─── Canonical namespaced tools ────────────────────────────────────────────
# Hosted surface (ADR-0004): the publish plane never ships multi-tenant.
# reference_clips_check is a maintenance tool: it walks EVERY active voice and
# would delete/rebuild global reference assets, so it stays on the local/admin
# (stdio) surface only (fix-reference-clips-hosted-global).
# content loop (add-video-content-loop) is local-only: collection depends on
# platform login state + the local ledger, so hosted stays at 23 tools.
HOSTED_EXCLUDED = {
    publish_video, publish_article,
    publish_validate_ready, publish_get_config, publish_simulate, publish_record,
    reference_clips_check,
    content_item_create, content_item_get, content_item_list, content_item_update,
    engagement_collect, engagement_list, metrics_collect, metrics_query,
    engagement_fetch, metrics_fetch,
    content_sync, content_sync_history,
    engagement_classify, engagement_draft, engagement_reply, engagement_record,
    review_submit,
    inbox_list,
    content_item_timeline,
    metric_dictionary,
    metrics_weekly_review,
    metrics_scorecard,
    metrics_trend,
    metrics_weekly_report,
    lessons_derive,
    lessons_list,
    edit_plan,
    edit_render,
    fleet_cadence_contract,
    fleet_cadence_board,
    platform_health,
    platform_health_reset,
}

CANONICAL_TOOLS = [
    generate_voice, generate_image, edit_image, generate_video_submit, video_job_status,
    models_voices, voiceover_assemble, reference_clips_check,
    render_video, render_still, render_document,
    templates_list, templates_get,
    assets_list, assets_get, assets_stats,
    registry_list_generators, registry_describe_generator,
    # source lane: hosted, deterministic, metered (strengthen-caas-serious-text)
    source_search, source_domains,
    # citation store + draft gate + verify (engine is fd-shilun, called over HTTP)
    citation_record, citation_list, citation_gate, citation_verify,
    # publish plane: stdio-only (hosted surface excludes it, ADR-0004)
    publish_video, publish_article,
    publish_validate_ready, publish_get_config, publish_simulate, publish_record,
    # content loop: stdio-only local ledger + engagement/metrics collection
    content_item_create, content_item_get, content_item_list, content_item_update,
    engagement_collect, engagement_list, metrics_collect, metrics_query,
    engagement_fetch, metrics_fetch,
    content_sync, content_sync_history,
    engagement_classify, engagement_draft, engagement_reply, engagement_record,
    review_submit,
    inbox_list,
    content_item_timeline,
    metric_dictionary,
    metrics_weekly_review,
    metrics_scorecard,
    metrics_trend,
    metrics_weekly_report,
    lessons_derive,
    lessons_list,
    edit_plan,
    edit_render,
    fleet_cadence_contract,
    fleet_cadence_board,
    platform_health,
    platform_health_reset,
]
for fn in CANONICAL_TOOLS:
    if is_hosted() and fn in HOSTED_EXCLUDED:
        continue
    mcp.tool()(fn)


# ─── Artifact retention (task 4.5) ─────────────────────────────────────────

ARTIFACT_TTL_DAYS = int(os.getenv("VAAS_ARTIFACT_TTL_DAYS", "30"))

# Top-level downloads/ dirs whose contents are shared across owners (the seed
# BGM library). GC must never remove a whole such directory for one asset row.
SHARED_ARTIFACT_DIRS = {"bgm"}


def gc_expired_artifacts(now: float | None = None, ttl_days: int = ARTIFACT_TTL_DAYS) -> int:
    """
    Delete rendered, unpublished assets older than the TTL along with their
    files; succeeded jobs and their assets survive until this TTL passes.
    Returns the number of assets removed.
    """
    import datetime
    import shutil

    from .db import get_connection, DB_PATH
    from .utils import DOWNLOADS_DIR

    cutoff = datetime.datetime.fromtimestamp(
        (now if now is not None else time.time()) - ttl_days * 86400,
        tz=datetime.timezone.utc,
    ).isoformat()
    conn = get_connection()
    # Skip anything a live row still references. The old query excluded only
    # `distribution`, so an asset referenced from `generation_jobs` (or
    # `variants` / `asset_history`) was selected for deletion and then blew up
    # on the FK constraint — and because this runs at STARTUP, the process
    # crash-looped: 2026-11-18 the asset from 2026-10-16 crossed the TTL and
    # took the hosted service down on every restart.
    #
    # The FK guard is the real invariant ("referenced ⇒ keep"), so it is
    # expressed once, over every referencing table, rather than maintained as a
    # list that drifts each time a new table appears.
    rows = conn.execute(
        "SELECT id, file_path, owner FROM assets WHERE stage = 'rendered' "
        "AND created_at < ? "
        "AND id NOT IN (SELECT asset_id FROM distribution WHERE asset_id IS NOT NULL) "
        "AND id NOT IN (SELECT asset_id FROM generation_jobs WHERE asset_id IS NOT NULL) "
        "AND id NOT IN (SELECT asset_id FROM variants WHERE asset_id IS NOT NULL) "
        "AND id NOT IN (SELECT asset_id FROM asset_history WHERE asset_id IS NOT NULL)",
        (cutoff,),
    ).fetchall()
    removed = 0
    for row in rows:
        # Delete BEFORE touching files: if a FK still blocks the row (a reference
        # table added after this query was written), the asset and its bytes must
        # both survive. The old order removed the files first, so a blocked
        # delete left a live asset row pointing at a directory that no longer
        # existed. A GC that cannot delete is not allowed to fail the process
        # either — this runs at startup.
        try:
            conn.execute("DELETE FROM assets WHERE id = ?", (row["id"],))
        except Exception as exc:  # sqlite3.IntegrityError and anything else
            log.warning("GC skipped %s (still referenced): %s", row["id"], exc)
            continue
        file_path = row["file_path"]
        if file_path:
            target = (DOWNLOADS_DIR / file_path).resolve()
            root = DOWNLOADS_DIR.resolve()
            if not target.is_relative_to(root):
                log.warning("GC refused: path escapes downloads: %s", target)
            else:
                parent = target.parent
                rel_parent = parent.relative_to(root)
                owner = row["owner"]
                scoped_prefix = (
                    None if owner in (None, "", SERVICE_OWNER)
                    else f"{owner}--"
                )
                # Shared resource dirs (seed BGM library) and the downloads
                # root hold more than this one asset — never rmtree them.
                shared = bool(rel_parent.parts) and rel_parent.parts[0] in SHARED_ARTIFACT_DIRS
                if parent == root or shared:
                    log.warning("GC kept shared path for %s: %s", row["id"], target)
                elif scoped_prefix and parent.name.startswith(scoped_prefix):
                    # This directory is the asset's own owner-scoped slug dir.
                    try:
                        shutil.rmtree(parent)
                    except OSError as exc:
                        log.warning("GC could not remove %s: %s", parent, exc)
                else:
                    # Historical/raw-slug path: remove only this asset's file,
                    # never a directory that may hold other assets.
                    try:
                        target.unlink()
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        log.warning("GC could not remove %s: %s", target, exc)
        removed += 1
    conn.commit()
    conn.close()
    return removed


# Tools whose cost is local compute (chromium/ffmpeg on our own machines) —
# a 0.0 rate is the design there, not a missing number. Everything NOT in this
# set that bills upstream must carry a real rate; see `_load_pricing`.
LOCAL_COMPUTE_TOOLS = {
    "render_video", "render_still", "render_document", "generate_cover",
    "voiceover_assemble",
}
# Deterministic-render sub-units that are free even inside a cloud-priced tool
# (e.g. render_video's own `render` unit alongside any paid `second` unit).
LOCAL_COMPUTE_UNITS = {"render"}
# Video lanes were priced 0.0 until 2026-11-22 (change expose-video-generation-lanes);
# they now carry a real rate, so the exemption set is empty. Kept as a named constant
# so a future deferral stays visible and dated instead of silently invisible.
DEFERRED_ZERO_PRICE_TOOLS: set[str] = set()
# Explicitly free hosted tools: 0.0 is the decision, not a missing number.
# source_* lanes call internal fd-* MCP services with no per-call upstream bill.
EXPLICITLY_FREE_TOOLS: set[str] = {"source_search"}

# Every (tool -> unit_types) the code passes to record_usage. Hosted boot
# refuses a pricing table that cannot price one of these, so a metered tool
# can never silently bill 0 (fix-source-search-unpriced).
METERED_TOOL_UNITS: dict[str, set[str]] = {
    "generate_voice": {"char"},
    "generate_image": {"image"},
    "edit_image": {"image"},
    "generate_video": {"second"},
    "generate_video_submit": {"second"},
    "generate_cover": {"render"},
    "render_video": {"second"},
    "render_still": {"render"},
    "render_document": {"render"},
    "source_search": {"source"},
}


def _unpriced_metered(pricing: dict) -> list[str]:
    """Metered tool/unit pairs with no entry in the pricing table."""
    priced = {k: v for k, v in pricing.items() if not k.startswith("_")}
    missing = []
    for tool, units in METERED_TOOL_UNITS.items():
        quoted = priced.get(tool) if isinstance(priced.get(tool), dict) else {}
        missing.extend(f"{tool}:{unit}" for unit in sorted(units) if unit not in quoted)
    return sorted(missing)


def _zero_priced_lanes(pricing: dict) -> list[str]:
    """Cloud-lane entries still sitting at 0.0 — each one is a free-money bug.

    A lane that bills upstream, recorded at 0.0, means every call is delivered
    at our cost and collected as zero. That never announces itself: the usage
    rollup just reports an amount of 0 for real traffic. So it is a boot
    condition, not a warning.

    Exemptions are explicit and narrow: local-compute tools (0.0 by design),
    the `render` sub-unit, and the tools listed in DEFERRED_ZERO_PRICE_TOOLS
    (whose pricing lands in another change). Anything else at 0.0 fails.
    """
    priced = {k: v for k, v in pricing.items() if not k.startswith("_")}
    offenders: list[str] = []
    for tool, units in priced.items():
        if tool in LOCAL_COMPUTE_TOOLS or tool in DEFERRED_ZERO_PRICE_TOOLS or tool in EXPLICITLY_FREE_TOOLS:
            continue
        if not isinstance(units, dict):
            continue
        paid = {u: r for u, r in units.items() if u not in LOCAL_COMPUTE_UNITS}
        if paid and all(float(r or 0) == 0.0 for r in paid.values()):
            offenders.append(tool)
    return sorted(offenders)


def _load_pricing(strict: bool) -> dict:
    """Hosted pricing load refuses silent zero-rated metering.

    strict=True (hosted startup): a missing/empty/unreadable table is a
    config error, not a 0.0 default — usage totals would lie forever.
    A cloud-billed lane still recorded at 0.0 is refused for the same reason
    (see `_zero_priced_lanes`).
    strict=False (local stdio): {} is fine; local rows are informational.
    """
    pricing_path = os.getenv("VAAS_PRICING_FILE", "pricing.json")
    try:
        with open(pricing_path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        if strict:
            raise RuntimeError(
                f"pricing configuration missing or unreadable: {pricing_path} ({e}); "
                f"hosted mode refuses silent zero-rated metering — set VAAS_PRICING_FILE "
                f"to a valid pricing table"
            ) from e
        return {}
    if not isinstance(doc, dict) or not doc:
        if strict:
            raise RuntimeError(
                f"pricing table {pricing_path} is empty — fill real rates or unset hosted mode"
            )
        return {}
    if strict:
        offenders = _zero_priced_lanes(doc)
        if offenders:
            raise RuntimeError(
                f"pricing table {pricing_path} rates these cloud lanes at 0.0: "
                f"{offenders} — every call would be delivered at our cost and "
                f"collected as zero. Fill real rates (or add the tool to "
                f"DEFERRED_ZERO_PRICE_TOOLS with the change that owns its pricing)."
            )
        unpriced = _unpriced_metered(doc)
        if unpriced:
            raise RuntimeError(
                f"pricing table {pricing_path} has no rate for metered tools: "
                f"{unpriced} — usage rows for these tools would total 0. Add the "
                f"entry (an explicit 0.0 plus EXPLICITLY_FREE_TOOLS if free)."
            )
    return doc


def _start_gc_scheduler() -> None:
    """Daily opportunistic GC thread (hosted mode only)."""
    def _loop():
        while True:
            time.sleep(86400)
            try:
                expire_stale_jobs()
                removed = gc_expired_artifacts()
                if removed:
                    log.info("GC reclaimed %d aged assets", removed)
            except Exception as e:
                # A silent disk-leak was the old behavior; disk pressure on
                # deploy nodes is a known incident class — speak instead.
                log.warning("GC cycle failed: %s", e)
    thread = threading.Thread(target=_loop, name="vaas-gc", daemon=True)
    thread.start()


# ─── Custom HTTP routes (hosted mode; local stdio never serves them) ───────

@mcp.custom_route("/health", methods=["GET"])
async def health(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "hosted": is_hosted()})


@mcp.custom_route("/download/{asset_id}", methods=["GET"])
async def download_asset(request: Request) -> JSONResponse:
    """Signed, expiring download for one owned asset.

    The HMAC signature (asset_id+owner+exp) IS the credential here — tenant
    agents never hold the service bearer (design D19), so no bearer check.
    """
    asset_id = request.path_params["asset_id"]
    q = request.query_params
    owner, exp, sig = q.get("owner"), q.get("exp"), q.get("signature")
    try:
        if not owner or not exp or not verify_download(asset_id, owner, int(exp), sig):
            return JSONResponse({"error": "invalid or expired link"}, status_code=403)
    except ValueError:
        return JSONResponse({"error": "invalid or expired link"}, status_code=403)

    asset = get_asset(asset_id, owner=owner)
    file_path = (asset or {}).get("file_path")
    if not asset or not file_path:
        return JSONResponse({"error": "asset not found"}, status_code=404)

    from .utils import DOWNLOADS_DIR
    from starlette.responses import FileResponse

    target = (DOWNLOADS_DIR / file_path).resolve()
    if not str(target).startswith(str(DOWNLOADS_DIR.resolve())) or not target.is_file():
        return JSONResponse({"error": "asset file missing"}, status_code=404)
    return FileResponse(
        target,
        filename=target.name,
        headers={
            # The HMAC URL is short-lived: a shared cache must not outlive it.
            "Cache-Control": "private, no-store, max-age=0",
            "Pragma": "no-cache",
        },
    )


@mcp.custom_route("/usage/summary", methods=["GET"])
async def usage_report(request: Request) -> JSONResponse:
    """Read-only priced usage rollup (owner x tool), service credential required."""
    if not service_auth_ok(request):
        return JSONResponse({"error": "authentication required"}, status_code=401)

    try:
        pricing = _load_pricing(strict=is_hosted())
    except RuntimeError as e:
        return JSONResponse({"error": f"pricing_unconfigured: {e}"}, status_code=503)

    def _price(row: dict) -> float:
        rate = (pricing.get(row["tool"]) or {}).get(row["unit_type"], 0.0)
        return round(float(row.get("units") or 0) * float(rate), 6)

    rows = usage_summary(
        owner=None,
        since=request.query_params.get("since"),
        until=request.query_params.get("until"),
    )
    for row in rows:
        row["amount"] = _price(row)
    total = round(sum(r["amount"] for r in rows), 6)
    return JSONResponse({"items": rows, "total_amount": total, "currency": pricing.get("currency", "CNY")})


# ─── Entry point ───────────────────────────────────────────────────────────

def main():
    """Run the MCP server: stdio locally, streamable HTTP in hosted mode."""
    ensure_db_exists()
    from .tools.render import ensure_bgm_library
    ensure_bgm_library()  # W4.1: 首启注册种子 BGM 曲库为全局资产（幂等）
    if is_hosted():
        # Pricing is a startup dependency of the hosted plane: a missing/
        # empty table means every usage total would silently be ¥0 —
        # refuse boot loudly instead (fix-hosted-generation-correctness).
        _load_pricing(strict=True)
        expire_stale_jobs()
        gc_expired_artifacts()
        _start_gc_scheduler()
        mcp.run(transport="http", host=os.getenv("VAAS_BIND", "0.0.0.0"),
                port=int(os.getenv("VAAS_PORT", "30950")))
    else:
        mcp.run()


if __name__ == "__main__":
    main()
