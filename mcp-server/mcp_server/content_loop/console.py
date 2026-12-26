"""视频内容窗口的读面编排（M12 / add-video-content-console）。只读。

- content_board(): 台账列表读面（过滤 / 搜索 / limit / 状态计数 / 待办标记）
- content_item_view(): 单条详情读面（成片 media_url / 审片 / 分发 / 评论 / 指标互动率 / lessons / 时间线）

口径全部复用既有读面：item 走 M1 store.get_item，timeline 走 M9 replay.build_timeline，
rates 走 M11 metrics.derive_effect_metrics；本模块只做编排，不另写统计。
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from ..db import database
from . import metrics as metrics_core
from . import ontology, replay, store
from .state import CONTENT_STATUSES

CONSOLE_VERSION = 1
DEFAULT_LIMIT = 50
MAX_LIMIT = 200

STATUS_LABELS = {
    "idea": "选题",
    "scripted": "脚本",
    "produced": "成片待审",
    "reviewed": "已过审",
    "confirmed": "待发布",
    "publishing": "分发中",
    "published": "已发布",
    "engaging": "互动中",
    "analyzed": "已归因",
    "learned": "已复盘",
}

PENDING_BY_STATUS = {"produced": "review", "reviewed": "confirm"}


def normalize_limit(limit) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("invalid_limit")
    return min(limit, MAX_LIMIT)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _downloads_root() -> Path:
    env = os.environ.get("VAAS_DOWNLOADS_DIR")
    if env:
        return Path(env).resolve()
    return (Path(database.VAAS_ROOT) / "downloads").resolve()


def _payload_dict(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def content_board(status=None, q=None, limit=DEFAULT_LIMIT) -> dict:
    """台账列表读面：{version, generated_at, items, total, counts_by_status, available}。"""
    limit = normalize_limit(limit)
    base = {"version": CONSOLE_VERSION, "generated_at": _utc_now_iso()}
    counts = {s: 0 for s in CONTENT_STATUSES}

    conn = database.get_connection()
    try:
        if not store.table_exists(conn, "content_items"):
            return {**base, "items": [], "total": 0, "counts_by_status": counts,
                    "available": False}
        rows = conn.execute(
            "SELECT id, slug, title, campaign, status, updated_at FROM content_items "
            "ORDER BY updated_at DESC, id ASC"
        ).fetchall()
        available = len(rows) > 0
        for r in rows:
            st = r["status"]
            if st in counts:
                counts[st] += 1

        has_dist = store.table_exists(conn, "distribution") and store.table_exists(conn, "assets")
        q_norm = q.strip().lower() if isinstance(q, str) else ""

        filtered = []
        for r in rows:
            if status is not None and r["status"] != status:
                continue
            if q_norm:
                title = (r["title"] or "").lower()
                slug = (r["slug"] or "").lower()
                if q_norm not in title and q_norm not in slug:
                    continue
            filtered.append(r)

        total = len(filtered)
        items = []
        for r in filtered[:limit]:
            platforms = []
            if has_dist and r["slug"]:
                platforms = [
                    x["platform"]
                    for x in conn.execute(
                        "SELECT DISTINCT d.platform FROM distribution d "
                        "JOIN assets a ON a.id = d.asset_id "
                        "WHERE a.slug = ? ORDER BY d.platform",
                        (r["slug"],),
                    )
                ]
            items.append(
                {
                    "id": r["id"],
                    "slug": r["slug"],
                    "title": r["title"],
                    "status": r["status"],
                    "status_label": STATUS_LABELS.get(r["status"], r["status"]),
                    "campaign": r["campaign"],
                    "platforms": platforms,
                    "pending": PENDING_BY_STATUS.get(r["status"]),
                    "updated_at": r["updated_at"],
                }
            )
        return {**base, "items": items, "total": total, "counts_by_status": counts,
                "available": available}
    finally:
        conn.close()


def _clips_for_slug(conn, slug) -> list:
    """assets 同 slug 的成片行 → clips（media_url 只在 downloads 根内给）。"""
    if not slug or not store.table_exists(conn, "assets"):
        return []
    rows = conn.execute(
        "SELECT id, type, stage, file_path, created_at FROM assets "
        "WHERE slug = ? AND file_path IS NOT NULL AND file_path != '' "
        "  AND (lower(type) = 'video' OR lower(file_path) LIKE '%.mp4') "
        "ORDER BY created_at, id",
        (slug,),
    ).fetchall()
    root = _downloads_root()
    clips = []
    for r in rows:
        raw = r["file_path"]
        p = Path(raw)
        if not p.is_absolute():
            p = Path(database.VAAS_ROOT) / p
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        media_url = None
        try:
            rel = resolved.relative_to(root)
            media_url = "/media/" + quote(rel.as_posix())
        except ValueError:
            media_url = None
        clips.append(
            {
                "asset_id": r["id"],
                "name": resolved.name,
                "file_path": raw,
                "media_url": media_url,
                "playable": bool(media_url is not None and resolved.is_file()),
                "stage": r["stage"],
                "created_at": r["created_at"],
            }
        )
    return clips


def _comments_for_item(conn, item_id) -> dict:
    threads = messages = pending_review = escalated = 0
    if store.table_exists(conn, "comment_threads"):
        row = conn.execute(
            "SELECT COUNT(*) AS n, "
            "SUM(CASE WHEN status = 'pending_review' THEN 1 ELSE 0 END) AS pr, "
            "SUM(CASE WHEN status = 'escalated' THEN 1 ELSE 0 END) AS esc "
            "FROM comment_threads WHERE content_item_id = ?",
            (item_id,),
        ).fetchone()
        threads = int(row["n"] or 0)
        pending_review = int(row["pr"] or 0)
        escalated = int(row["esc"] or 0)
        if store.table_exists(conn, "comment_messages"):
            messages = int(
                conn.execute(
                    "SELECT COUNT(*) FROM comment_messages m "
                    "JOIN comment_threads t ON t.id = m.thread_id "
                    "WHERE t.content_item_id = ?",
                    (item_id,),
                ).fetchone()[0]
                or 0
            )
    return {
        "threads": threads,
        "messages": messages,
        "pending_review": pending_review,
        "escalated": escalated,
    }


def _metrics_for_item(conn, item_id) -> dict:
    if not store.table_exists(conn, "metrics_snapshots"):
        return {}
    rows = conn.execute(
        "SELECT platform, source, fetched_at, payload FROM metrics_snapshots "
        "WHERE content_item_id = ? ORDER BY fetched_at DESC, id DESC",
        (item_id,),
    ).fetchall()
    out = {}
    for r in rows:
        platform = r["platform"]
        if platform in out:
            continue
        if not ontology.is_trusted_source(r["source"], platform):
            continue
        payload = _payload_dict(r["payload"])
        status = payload.get("status")
        entry = {
            "platform": platform,
            "source": r["source"],
            "trusted": True,
            "fetched_at": r["fetched_at"],
            "status": status or "error",
            "metrics": None,
            "rates": None,
            "engagement_rate": None,
        }
        if status == "ok":
            try:
                rates = metrics_core.derive_effect_metrics(payload.get("metrics"))
            except ValueError:
                rates = None
            if rates is not None:
                entry["metrics"] = {k: rates[k] for k in metrics_core.METRIC_KEYS}
                entry["rates"] = {k: rates[k] for k in metrics_core.DERIVED_KEYS}
                entry["engagement_rate"] = rates["engagement_rate"]
        out[platform] = entry
    return out


def _lessons_for_item(conn, item_id) -> list:
    if not store.table_exists(conn, "content_notes"):
        return []
    rows = conn.execute(
        "SELECT id, content_item_id, note, confidence, expires_at, created_at FROM content_notes "
        "WHERE kind = 'lesson' AND content_item_id = ? ORDER BY created_at, id",
        (item_id,),
    ).fetchall()
    out = []
    for r in rows:
        note = store.decode_json(r["note"])
        observation = note.get("observation") if isinstance(note, dict) else None
        out.append(
            {
                "id": r["id"],
                "content_item_id": r["content_item_id"],
                "note": note,
                "observation": observation,
                "confidence": r["confidence"],
                "expires_at": r["expires_at"],
                "created_at": r["created_at"],
            }
        )
    return out


def content_item_view(item_id_or_slug) -> dict:
    """单条详情读面。未知 id → ValueError("not_found")；空链不抛错。"""
    try:
        item = store.get_item(item_id_or_slug)
    except (LookupError, KeyError, ValueError):
        item = None
    if item is None:
        raise ValueError("not_found")

    item_id = item.get("id")
    conn = database.get_connection()
    try:
        clips = _clips_for_slug(conn, item.get("slug"))
        comments = _comments_for_item(conn, item_id)
        metrics = _metrics_for_item(conn, item_id)
        lessons = _lessons_for_item(conn, item_id)
    finally:
        conn.close()

    try:
        tl = replay.build_timeline(item_id_or_slug)
    except LookupError:
        raise ValueError("not_found")
    timeline = {
        "events": tl["events"],
        "counts": tl["counts"],
        "limit": tl["limit"],
        "truncated": tl["truncated"],
    }

    return {
        "version": CONSOLE_VERSION,
        "item": item,
        "review": item.get("review"),
        "distributions": item.get("distributions") or [],
        "clips": clips,
        "comments": comments,
        "metrics": metrics,
        "lessons": lessons,
        "timeline": timeline,
    }