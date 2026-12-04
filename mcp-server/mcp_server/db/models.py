"""
Asset store CRUD helpers for the unified VAAS material database.

Asset-oriented API (insert_asset/get_asset/list_assets/update_asset_stage,
upsert_variant, insert_distribution, record_asset_history, get_lineage).
Legacy names (insert_content/get_content/list_content/update_content_status)
remain as thin aliases so existing generators/skills keep working.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from .database import get_connection

SERVICE_OWNER = "service"
JOB_TTL_HOURS = 24


def scoped_asset_slug(slug: str, owner: str) -> str:
    """Namespace a caller-supplied slug by owner (hosted multi-tenant).

    assets.slug is globally unique; two tenants composing the SAME
    deterministic plan (identical storyboard/voiceover → same hash slug)
    would collide without the owner prefixing. Local 'service' owner keeps
    the raw slug so local/dev and historical rows stay addressable.
    """
    if owner in (None, "", SERVICE_OWNER):
        return slug
    return f"{owner}--{slug}"


def generate_id() -> str:
    """Generate a UUID for asset records."""
    return str(uuid.uuid4())


# ─── Assets ────────────────────────────────────────────────────────────────

def insert_asset(
    type: str,
    slug: str,
    file_path: Optional[str] = None,
    metadata: Optional[dict] = None,
    stage: str = "draft",
    id: Optional[str] = None,
    title: Optional[str] = None,
    parent_id: Optional[str] = None,
    lineage_root: Optional[str] = None,
    provider: Optional[str] = None,
    video_id: Optional[int] = None,
    owner: str = SERVICE_OWNER,
) -> str:
    """
    Insert a new asset record.

    Args:
        type: Asset type (video/article/image/audio/presentation/cover/copy)
        slug: Human-readable identifier (unique)
        file_path: Relative path from downloads/ (optional)
        metadata: Structured metadata (JSON-serializable)
        stage: draft|rendered|published|failed
        id: Optional custom ID. Auto-generated if not provided.
        title: Optional human title
        parent_id: Parent asset id (lineage: demand -> master -> variant)
        lineage_root: Root id of the lineage tree (defaults to self id)
        provider: Which generator provider produced this asset
        video_id: Optional link to the video detail row
        owner: Tenant owner ('service' for local/internal rows)

    Returns:
        The asset ID
    """
    asset_id = id or generate_id()
    if not lineage_root:
        lineage_root = asset_id
    conn = get_connection()

    conn.execute(
        """
        INSERT INTO assets (id, slug, type, stage, title, parent_id, lineage_root,
                            provider, file_path, metadata, video_id, owner)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (asset_id, slug, type, stage, title, parent_id, lineage_root,
         provider, file_path, json.dumps(metadata) if metadata else None, video_id, owner)
    )
    conn.commit()
    conn.close()

    return asset_id


def insert_asset_idempotent(
    type: str,
    slug: str,
    file_path: Optional[str] = None,
    metadata: Optional[dict] = None,
    stage: str = "rendered",
    owner: str = SERVICE_OWNER,
    **_ignored,
) -> tuple[str, bool]:
    """Insert an asset, treating a slug-unique collision as "already written".

    Concurrent identical requests (same plan key / same caller slug) both pass
    the replay lookup before either commits; the loser used to surface
    `UNIQUE constraint failed: assets.slug` as a 500 (2026-11-09 并发实测).
    Here the loser adopts the winner's row instead. Returns (asset_id, created).
    """
    try:
        return insert_asset(type=type, slug=slug, file_path=file_path,
                            metadata=metadata, stage=stage, owner=owner), True
    except Exception as exc:  # sqlite3.IntegrityError without importing sqlite3 here
        if "UNIQUE" not in str(exc).upper():
            raise
        row = get_asset_by_slug(slug, owner=owner)
        if row is None:
            raise
        return row["id"], False


# Backward-compat alias: generators/skills call insert_content(..., status=...)
def insert_content(
    type: str,
    slug: str,
    file_path: str,
    metadata: Optional[dict] = None,
    status: str = "draft",
    id: Optional[str] = None,
    owner: str = SERVICE_OWNER,
) -> str:
    return insert_asset(
        type=type, slug=slug, file_path=file_path,
        metadata=metadata, stage=status, id=id, title=slug, owner=owner,
    )


def _parse(row) -> dict:
    asset = dict(row)
    if asset.get("metadata"):
        asset["metadata"] = json.loads(asset["metadata"])
    return asset


def _enrich(asset: dict) -> dict:
    """Attach variants, distribution, and lineage to an asset dict."""
    asset_id = asset["id"]
    conn = get_connection()
    asset["variants"] = [dict(r) for r in conn.execute(
        "SELECT platform, title, body, tags, cover_path, extra FROM variants "
        "WHERE asset_id = ? ORDER BY platform", (asset_id,))]
    asset["distribution"] = [dict(r) for r in conn.execute(
        "SELECT platform, url, status, error_message, published_at FROM distribution "
        "WHERE asset_id = ? ORDER BY published_at DESC", (asset_id,))]
    asset["lineage"] = _lineage_nodes(conn, asset_id)
    conn.close()
    return asset


def _lineage_nodes(conn, asset_id: str) -> list[dict]:
    """Collect the full lineage tree (root + all nodes sharing the root)."""
    row = conn.execute("SELECT lineage_root FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not row:
        return []
    root = row["lineage_root"]
    return [dict(r) for r in conn.execute(
        "SELECT id, slug, type, stage, parent_id FROM assets "
        "WHERE lineage_root = ? ORDER BY created_at", (root,))]


def _owner_visible(row, owner: Optional[str]) -> bool:
    """owner=None (local/admin) sees everything; a tenant only sees its own rows.

    Exception (W4.1 种子曲库): platform-seeded BGM assets (owner=service) are
    a global library — every tenant can see/reference/download them. Other
    service rows and other tenants' assets stay isolated.
    """
    if owner is None:
        return True
    row_owner = row["owner"] or SERVICE_OWNER
    if row_owner == owner:
        return True
    return row_owner == SERVICE_OWNER and row["type"] == "bgm"


def _owner_visible_sql(owner: Optional[str], alias: str = "") -> tuple[str, list]:
    """SQL twin of `_owner_visible` so list/stats share one visibility rule.

    Returns (condition, params); None owner means "no filter". `alias` is the
    table qualifier for JOINs (e.g. "a" -> "a.owner").
    """
    if owner is None:
        return "", []
    p = f"{alias}." if alias else ""
    return (f"(COALESCE({p}owner, 'service') = ? OR "
            f"(COALESCE({p}owner, 'service') = ? AND {p}type = 'bgm'))",
            [owner, SERVICE_OWNER])


def get_asset(asset_id: str, owner: Optional[str] = None) -> Optional[dict]:
    """Get a full asset record (with variants/distribution/lineage) by ID."""
    conn = get_connection()
    row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    conn.close()
    if not row or not _owner_visible(row, owner):
        return None
    return _enrich(_parse(row))


def get_asset_by_slug(slug: str, owner: Optional[str] = None) -> Optional[dict]:
    """Get a full asset record by slug."""
    conn = get_connection()
    row = conn.execute("SELECT * FROM assets WHERE slug = ?", (slug,)).fetchone()
    conn.close()
    if not row or not _owner_visible(row, owner):
        return None
    return _enrich(_parse(row))


def delete_asset(asset_id: str, owner: str) -> None:
    """Delete one asset row owned by `owner` (files are reclaimed by GC).

    Owner is mandatory: an unscoped delete let a hosted call remove another
    owner's asset by id (fix-reference-clips-hosted-global).
    """
    conn = get_connection()
    conn.execute("DELETE FROM assets WHERE id = ? AND owner = ?", (asset_id, owner))
    conn.commit()
    conn.close()


# Backward-compat aliases used by skills/query.py and skills/publish.py
def get_content(content_id: str) -> Optional[dict]:
    return get_asset(content_id)


def get_content_by_slug(slug: str) -> Optional[dict]:
    return get_asset_by_slug(slug)


def list_assets(
    type: Optional[str] = None,
    stage: Optional[str] = None,
    limit: int = 100,
    owner: Optional[str] = None,
    offset: int = 0,
) -> list[dict]:
    """List asset summaries with optional filters (owner=None sees all rows).

    `limit` is clamped here as a last line of defence: SQLite's `LIMIT -1`
    means "unbounded", so a caller-supplied negative/oversized limit must never
    reach the SQL unclamped. Upper bound is 501 (not 500) because the skill
    fetches limit+1 as a truncation sentinel; the public 500 cap lives in
    skills/query.list_assets.
    """
    limit = max(1, min(int(limit), 501))
    offset = max(0, int(offset))
    conn = get_connection()
    query = "SELECT * FROM assets"
    params = []
    conditions = []
    if type:
        conditions.append("type = ?")
        params.append(type)
    if stage:
        conditions.append("stage = ?")
        params.append(stage)
    if owner is not None:
        # 可见性必须与 _owner_visible 同口径：本租户的行 + 平台种子曲库。
        cond, vis_params = _owner_visible_sql(owner)
        conditions.append(cond)
        params.extend(vis_params)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    rows = [_parse(r) for r in conn.execute(query, params).fetchall()]
    conn.close()
    return rows


def list_content(type: Optional[str] = None, status: Optional[str] = None, limit: int = 100) -> list[dict]:
    return list_assets(type=type, stage=status, limit=limit)


def update_asset_stage(asset_id: str, stage: str, action: Optional[str] = None,
                       *, owner: str) -> None:
    """Update the stage of an asset **owned by `owner`** and record history.

    Owner is mandatory and always part of the WHERE clause: a caller that only
    knows another tenant's asset id must not be able to flip its stage (same
    guard `delete_asset` already has). Returns silently if the row is not the
    caller's — matching delete's no-op-on-mismatch behaviour.
    """
    conn = get_connection()
    cur = conn.execute(
        "UPDATE assets SET stage = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND COALESCE(owner, 'service') = ?",
        (stage, asset_id, owner)
    )
    if cur.rowcount == 0:
        conn.close()
        return
    conn.execute(
        "INSERT INTO asset_history (asset_id, timestamp, action, details) VALUES (?, ?, ?, ?)",
        (asset_id, datetime.now().isoformat(), action or f"stage:{stage}",
         json.dumps({"owner": owner}))
    )
    conn.commit()
    conn.close()


def update_content_status(content_id: str, status: str, *, owner: str = SERVICE_OWNER) -> None:
    update_asset_stage(content_id, status, owner=owner)


def update_asset_metadata(asset_id: str, patch: dict, *, owner: str) -> None:
    """Merge keys into an owned asset's JSON metadata (no-op if not owned/missing).

    Owner is required for the same reason as `update_asset_stage`: metadata is
    tenant data and must not be overwritable by bare asset id.
    """
    conn = get_connection()
    row = conn.execute(
        "SELECT metadata FROM assets WHERE id = ? AND COALESCE(owner, 'service') = ?",
        (asset_id, owner)).fetchone()
    if not row:
        conn.close()
        return
    meta = json.loads(row["metadata"]) if row["metadata"] else {}
    meta.update(patch)
    conn.execute(
        "UPDATE assets SET metadata = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND COALESCE(owner, 'service') = ?",
        (json.dumps(meta), asset_id, owner))
    conn.execute(
        "INSERT INTO asset_history (asset_id, timestamp, action, details) VALUES (?, ?, ?, ?)",
        (asset_id, datetime.now().isoformat(), "metadata:update",
         json.dumps({"owner": owner, "keys": sorted(patch)}))
    )
    conn.commit()
    conn.close()


def record_asset_history(asset_id: str, action: str, details: Optional[str] = None) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO asset_history (asset_id, timestamp, action, details) VALUES (?, ?, ?, ?)",
        (asset_id, datetime.now().isoformat(), action, details)
    )
    conn.commit()
    conn.close()


# ─── Variants ──────────────────────────────────────────────────────────────

def upsert_variant(
    asset_id: str,
    platform: str,
    title: Optional[str] = None,
    body: Optional[str] = None,
    tags: Optional[list[str]] = None,
    cover_path: Optional[str] = None,
    extra: Optional[dict] = None,
) -> None:
    """Upsert the platform-adapted version of an asset."""
    conn = get_connection()
    conn.execute(
        """
        INSERT INTO variants (asset_id, platform, title, body, tags, cover_path, extra)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(asset_id, platform) DO UPDATE SET
            title = COALESCE(excluded.title, variants.title),
            body = COALESCE(excluded.body, variants.body),
            tags = COALESCE(excluded.tags, variants.tags),
            cover_path = COALESCE(excluded.cover_path, variants.cover_path),
            extra = COALESCE(excluded.extra, variants.extra)
        """,
        (asset_id, platform, title, body,
         json.dumps(tags) if tags else None, cover_path,
         json.dumps(extra) if extra else None)
    )
    conn.commit()
    conn.close()


def get_variants(asset_id: str) -> list[dict]:
    conn = get_connection()
    rows = [dict(r) for r in conn.execute(
        "SELECT platform, title, body, tags, cover_path, extra FROM variants "
        "WHERE asset_id = ? ORDER BY platform", (asset_id,))]
    conn.close()
    for r in rows:
        if r.get("tags"):
            try:
                r["tags"] = json.loads(r["tags"])
            except json.JSONDecodeError:
                pass
        if r.get("extra"):
            try:
                r["extra"] = json.loads(r["extra"])
            except json.JSONDecodeError:
                pass
    return rows


# ─── Distribution ──────────────────────────────────────────────────────────

def insert_distribution(
    asset_id: str,
    platform: str,
    url: Optional[str] = None,
    status: str = "pending",
    error_message: Optional[str] = None,
    video_id: Optional[int] = None,
    recipient: Optional[str] = None,
    ack_declared: Optional[str] = None,
    ack_actual: Optional[str] = None,
    downgraded: bool = False,
    idem_key: Optional[str] = None,
) -> int:
    """Insert/update a distribution record.

    Identity is (asset, platform, recipient) since the CaaS change: the same
    content may be broadcast to a platform AND delivered to a named recipient
    on that same platform, and those are two receipts, not one. `recipient=None`
    keeps the legacy meaning exactly ("the platform broadcast"), so old callers
    that never pass it collapse to one row per (asset, platform) as before.

    The conflict target must match the partial unique index
    `uq_distribution_asset_platform_recipient` (COALESCE(recipient,'')), which
    is why the target is spelled out rather than left as the bare column list.
    """
    conn = get_connection()
    conn.execute(
        """
        INSERT INTO distribution
            (asset_id, video_id, platform, url, status, error_message, published_at,
             recipient, ack_declared, ack_actual, downgraded, idem_key)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(asset_id, platform, COALESCE(recipient, '')) DO UPDATE SET
            url = COALESCE(excluded.url, distribution.url),
            status = excluded.status,
            error_message = excluded.error_message,
            published_at = excluded.published_at,
            ack_declared = COALESCE(excluded.ack_declared, distribution.ack_declared),
            ack_actual = COALESCE(excluded.ack_actual, distribution.ack_actual),
            downgraded = excluded.downgraded,
            idem_key = COALESCE(excluded.idem_key, distribution.idem_key)
        """,
        (asset_id, video_id, platform, url, status, error_message, datetime.now().isoformat(),
         recipient, ack_declared, ack_actual, 1 if downgraded else 0, idem_key)
    )
    conn.commit()
    distribution_id = conn.execute(
        "SELECT id FROM distribution WHERE asset_id = ? AND platform = ? AND COALESCE(recipient, '') = COALESCE(?, '')",
        (asset_id, platform, recipient)).fetchone()["id"]
    conn.close()
    return distribution_id


def get_distribution_by_asset(asset_id: str) -> list[dict]:
    conn = get_connection()
    rows = [dict(r) for r in conn.execute(
        "SELECT platform, url, status, error_message, published_at FROM distribution "
        "WHERE asset_id = ? ORDER BY published_at DESC", (asset_id,))]
    conn.close()
    return rows


def get_distribution_by_content(content_id: str) -> list[dict]:
    return get_distribution_by_asset(content_id)


def get_asset_stats(owner: Optional[str] = None) -> dict:
    """Aggregate stats: counts by type/stage and by platform (owner=None sees all).

    Uses the SAME visibility predicate as `list_assets` (`_owner_visible_sql`),
    so a tenant that can list platform-seeded BGM also sees it in by_type, and
    its distributions count in by_platform. Previously stats hardcoded strict
    `owner = ?`, so list showed seed BGM but stats did not.
    """
    conn = get_connection()
    vis_cond, vis_params = _owner_visible_sql(owner)
    where = f"WHERE {vis_cond}" if vis_cond else ""
    by_type = [dict(r) for r in conn.execute(
        f"SELECT type, COUNT(*) count FROM assets {where} GROUP BY type ORDER BY count DESC",
        vis_params)]
    by_stage = [dict(r) for r in conn.execute(
        f"SELECT stage, COUNT(*) count FROM assets {where} GROUP BY stage ORDER BY count DESC",
        vis_params)]
    if owner is None:
        by_platform = [dict(r) for r in conn.execute(
            "SELECT platform, COUNT(*) count FROM distribution GROUP BY platform ORDER BY count DESC")]
    else:
        # distribution has no owner column; filter via the asset's visibility
        # set (own rows + platform seed BGM).
        join_cond, join_params = _owner_visible_sql(owner, "a")
        by_platform = [dict(r) for r in conn.execute(
            "SELECT d.platform, COUNT(*) count FROM distribution d "
            f"JOIN assets a ON a.id = d.asset_id WHERE {join_cond} "
            "GROUP BY d.platform ORDER BY count DESC", join_params)]
    conn.close()
    return {
        "total_assets": sum(t["count"] for t in by_type),
        "total_distributions": sum(p["count"] for p in by_platform),
        "by_type": by_type,
        "by_stage": by_stage,
        "by_platform": by_platform,
    }


# ─── Generation jobs (hosted async video) ──────────────────────────────────

def insert_job(
    owner: str,
    kind: str,
    provider_task_id: str,
    slug: Optional[str] = None,
    ttl_hours: int = JOB_TTL_HOURS,
    job_id: Optional[str] = None,
) -> str:
    job_id = job_id or generate_id()
    expires = (
        datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
    ).isoformat()
    conn = get_connection()
    conn.execute(
        "INSERT INTO generation_jobs (id, owner, kind, status, provider_task_id, slug, expires_at) "
        "VALUES (?, ?, ?, 'running', ?, ?, ?)",
        (job_id, owner, kind, provider_task_id, slug, expires))
    conn.commit()
    conn.close()
    return job_id


def get_job(job_id: str, owner: Optional[str] = None) -> Optional[dict]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM generation_jobs WHERE id = ?", (job_id,)).fetchone()
    conn.close()
    if not row or not _owner_visible(row, owner):
        return None
    return dict(row)


def update_job(
    job_id: str,
    status: Optional[str] = None,
    asset_id: Optional[str] = None,
    error: Optional[str] = None,
    expected_status: Optional[str] = None,
) -> bool:
    """Update a job; returns True when the row matched.

    `expected_status` makes the transition a compare-and-set: only a job still
    in that status is updated. Concurrent pollers use it to claim the terminal
    state exactly once, so a job is never finalized (or billed) twice.
    """
    sets, params = ["updated_at = CURRENT_TIMESTAMP"], []
    if status is not None:
        sets.append("status = ?")
        params.append(status)
    if asset_id is not None:
        sets.append("asset_id = ?")
        params.append(asset_id)
    if error is not None:
        sets.append("error = ?")
        params.append(error)
    params.append(job_id)
    where = "id = ?"
    if expected_status is not None:
        where += " AND status = ?"
        params.append(expected_status)
    conn = get_connection()
    cur = conn.execute(f"UPDATE generation_jobs SET {', '.join(sets)} WHERE {where}", params)
    conn.commit()
    conn.close()
    return cur.rowcount == 1


def expire_stale_jobs(now: Optional[datetime] = None) -> int:
    """Flip non-terminal jobs past their expires_at to 'expired'; returns count."""
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    conn = get_connection()
    cur = conn.execute(
        "UPDATE generation_jobs SET status = 'expired', updated_at = CURRENT_TIMESTAMP "
        "WHERE expires_at < ? AND status IN ('queued', 'running')", (stamp,))
    conn.commit()
    count = cur.rowcount
    conn.close()
    return count


# ─── Usage metering ─────────────────────────────────────────────────────────

def record_usage(
    owner: str,
    tool: str,
    provider: str,
    model: Optional[str],
    units: float,
    unit_type: str,
    credential_source: str,
    asset_id: Optional[str] = None,
) -> None:
    conn = get_connection()
    conn.execute(
        "INSERT INTO generation_usage (owner, tool, provider, model, units, unit_type, "
        "credential_source, asset_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (owner, tool, provider, model, units, unit_type, credential_source, asset_id))
    conn.commit()
    conn.close()


def usage_summary(
    owner: Optional[str] = None,
    since: Optional[str] = None,
    until: Optional[str] = None,
) -> list[dict]:
    """Aggregate usage by (owner, tool, credential_source) with optional window."""
    conn = get_connection()
    conditions, params = [], []
    if owner is not None:
        conditions.append("owner = ?")
        params.append(owner)
    if since:
        conditions.append("created_at >= ?")
        params.append(since)
    if until:
        conditions.append("created_at <= ?")
        params.append(until)
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    rows = [dict(r) for r in conn.execute(
        f"SELECT owner, tool, provider, credential_source, COUNT(*) calls, "
        f"SUM(units) units, unit_type FROM generation_usage {where} "
        f"GROUP BY owner, tool, provider, credential_source, unit_type "
        f"ORDER BY owner, tool", params)]
    conn.close()
    return rows


# ─── Serious-text citations (openspec: strengthen-caas-serious-text) ────────

CITATION_STATUSES = ("resolvable", "authentic", "supported", "pending", "blocked")


def insert_citation(
    asset_id: str,
    source: str,
    stable_id: str,
    as_of: str,
    owner: str = SERVICE_OWNER,
    status: str = "resolvable",
    ref_meta: Optional[dict] = None,
    id: Optional[str] = None,
) -> str:
    """Record one citation bound to an asset (provenance triple + status)."""
    if status not in CITATION_STATUSES:
        raise ValueError(f"unknown citation status: {status}. Available: {CITATION_STATUSES}")
    cite_id = id or generate_id()
    conn = get_connection()
    conn.execute(
        "INSERT INTO citations (id, asset_id, owner, source, stable_id, as_of, status, ref_meta) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (cite_id, asset_id, owner, source, stable_id, as_of, status,
         json.dumps(ref_meta) if ref_meta else None),
    )
    conn.commit()
    conn.close()
    return cite_id


def get_citation(cite_id: str, owner: Optional[str] = None) -> Optional[dict]:
    """Fetch a citation by id; tenant callers only see their own rows."""
    conn = get_connection()
    row = conn.execute("SELECT * FROM citations WHERE id = ?", (cite_id,)).fetchone()
    conn.close()
    if not row:
        return None
    cite = dict(row)
    if cite.get("ref_meta"):
        cite["ref_meta"] = json.loads(cite["ref_meta"])
    if owner is not None and (cite.get("owner") or SERVICE_OWNER) != owner:
        return None
    return cite


def list_citations(asset_id: str, owner: Optional[str] = None) -> list[dict]:
    """List an asset's citations in creation order."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM citations WHERE asset_id = ? ORDER BY created_at", (asset_id,)
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        if d.get("ref_meta"):
            d["ref_meta"] = json.loads(d["ref_meta"])
        if owner is not None and (d.get("owner") or SERVICE_OWNER) != owner:
            continue
        out.append(d)
    return out


def update_citation_status(cite_id: str, status: str) -> None:
    """Set a citation's verification status (caller has already resolved owner)."""
    if status not in CITATION_STATUSES:
        raise ValueError(f"unknown citation status: {status}. Available: {CITATION_STATUSES}")
    conn = get_connection()
    conn.execute("UPDATE citations SET status = ? WHERE id = ?", (status, cite_id))
    conn.commit()
    conn.close()
