"""
Asset query tools: list / get / stats over the unified material store.
"""

from typing import Optional

from ..db import (
    list_assets as db_list_assets,
    get_asset as db_get_asset,
    get_asset_by_slug as db_get_asset_by_slug,
    get_asset_stats as db_get_asset_stats,
)


ASSET_TYPES = {"video", "image", "audio", "bgm", "doc", "graphic", "chart",
               "cover", "copy", "presentation", "article"}
ASSET_STAGES = {"draft", "rendered", "published", "failed"}
MAX_LIMIT = 500


def list_assets(
    type: Optional[str] = None,
    stage: Optional[str] = None,
    limit: int = 100,
    owner: Optional[str] = None,
    offset: int = 0,
) -> dict:
    """
    List asset summaries with optional filters.

    Args:
        type: Optional filter by asset type (video/article/image/audio/...)
        stage: Optional filter by stage (draft/rendered/published/failed)
        limit: Maximum number of records to return (clamped to 1..500)
        offset: Number of records to skip (pagination cursor)

    Returns:
        Dict with items[], count, truncated and (when truncated) next_offset.
        Unknown type/stage raises instead of silently returning an empty set.
    """
    if type is not None and type not in ASSET_TYPES:
        raise ValueError(f"unknown asset type: {type}. Available: {sorted(ASSET_TYPES)}")
    if stage is not None and stage not in ASSET_STAGES:
        raise ValueError(f"unknown asset stage: {stage}. Available: {sorted(ASSET_STAGES)}")
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    # Ask for one extra row to detect truncation without a second COUNT query.
    items = db_list_assets(type=type, stage=stage, limit=limit + 1,
                           owner=owner, offset=offset)
    truncated = len(items) > limit
    items = items[:limit]
    simplified = [{
        "id": i["id"],
        "slug": i["slug"],
        "type": i["type"],
        "stage": i["stage"],
        "title": i.get("title"),
        "provider": i.get("provider"),
        "created_at": i["created_at"],
    } for i in items]
    result = {"items": simplified, "count": len(simplified), "truncated": truncated}
    if truncated:
        result["next_offset"] = offset + limit
    return result


def get_asset(id: Optional[str] = None, slug: Optional[str] = None,
              owner: Optional[str] = None) -> dict:
    """
    Get full asset details including lineage, variants, and distribution history.

    Args:
        id: Asset UUID (optional if slug provided)
        slug: Human-readable identifier (optional if id provided)

    Returns:
        Full asset dict with lineage tree, per-platform variants, distribution history

    Raises:
        ValueError: If neither id nor slug provided, or asset not found
    """
    if not id and not slug:
        raise ValueError("Either id or slug must be provided")

    asset = (db_get_asset(id, owner=owner) if id
             else db_get_asset_by_slug(slug, owner=owner))
    if not asset:
        raise ValueError(f"Asset not found: {id or slug}")
    return asset


def get_asset_stats() -> dict:
    """Aggregate stats over all assets and distributions."""
    return db_get_asset_stats()


# ─── Backward-compat aliases (used by old tool names) ─────────────────────

def list_content(
    type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 100,
) -> dict:
    return list_assets(type=type, stage=status, limit=limit)


def get_content(id: Optional[str] = None, slug: Optional[str] = None) -> dict:
    return get_asset(id=id, slug=slug)
