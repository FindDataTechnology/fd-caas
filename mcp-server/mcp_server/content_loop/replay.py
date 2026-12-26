"""闭环回放时间线（M9 / add-video-loop-replay）。只读聚合。

七类事件：created / review / distribution / comment / reply / metrics / note；按真实时刻升序
（跨格式可比），`at=None` 的排最后，同一时刻按 seq 稳定；counts 为全量计数，limit 截断带 truncated。
"""

import json
from datetime import datetime, timezone

from ..db import database
from . import ontology, store
from .store import table_exists

REPLAY_VERSION = 1
EVENT_TYPES = ("created", "review", "distribution", "comment", "reply", "metrics", "note")
DEFAULT_LIMIT = 100
MIN_LIMIT = 1
MAX_LIMIT = 500


def normalize_limit(limit) -> int:
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit < MIN_LIMIT
        or limit > MAX_LIMIT
    ):
        raise ValueError("invalid_limit")
    return limit


def _epoch(at):
    """时间串 → epoch 秒；naive 视为 UTC；None / 空串 / 不可解析 → None。"""
    if at is None:
        return None
    s = str(at).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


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


def build_timeline(item_id_or_slug, limit=DEFAULT_LIMIT) -> dict:
    limit = normalize_limit(limit)
    item = store.get_item(item_id_or_slug)
    if item is None:
        raise LookupError("not_found")

    item_id = item.get("id")
    events = []
    seq = 0

    def _add(type_, at, **fields):
        nonlocal seq
        ev = {"type": type_, "at": at, "seq": seq}
        ev.update(fields)
        events.append(ev)
        seq += 1

    # 1. created（恒有）
    _add("created", item.get("created_at"), slug=item.get("slug"), title=item.get("title"))

    # 2. review（review 为 dict 且非空才产事件）
    review = item.get("review")
    if isinstance(review, dict) and review:
        _add(
            "review",
            review.get("reviewed_at") or item.get("updated_at"),
            passed=review.get("passed"),
            issues=review.get("issues"),
            checks=review.get("checks"),
            reviewer=review.get("reviewer"),
            note=review.get("note"),
        )

    conn = database.get_connection()
    try:
        slug = item.get("slug")

        # 3. distribution
        if slug and table_exists(conn, "distribution") and table_exists(conn, "assets"):
            rows = conn.execute(
                """SELECT d.platform, d.url, d.status, d.recipient, d.published_at, d.created_at
                     FROM distribution d JOIN assets a ON a.id = d.asset_id
                    WHERE a.slug = ? ORDER BY d.id""",
                (slug,),
            ).fetchall()
            for r in rows:
                _add(
                    "distribution",
                    r["published_at"] or r["created_at"],
                    platform=r["platform"],
                    url=r["url"],
                    status=r["status"],
                    recipient=r["recipient"],
                )

        # 4. comment
        n_comment = 0
        if table_exists(conn, "comment_threads"):
            rows = conn.execute(
                """SELECT id, platform, author, text, category, sentiment, status, first_seen_at
                     FROM comment_threads WHERE content_item_id = ?
                    ORDER BY first_seen_at, id""",
                (item_id,),
            ).fetchall()
            n_comment = len(rows)
            for r in rows:
                _add(
                    "comment",
                    r["first_seen_at"],
                    thread_id=r["id"],
                    platform=r["platform"],
                    author=r["author"],
                    text=r["text"],
                    category=r["category"],
                    sentiment=r["sentiment"],
                    status=r["status"],
                )

        # 5. reply（out 方向消息；sent_at 为空 = 未发送草稿）
        n_reply = 0
        if table_exists(conn, "comment_threads") and table_exists(conn, "comment_messages"):
            rows = conn.execute(
                """SELECT m.id AS message_id, m.thread_id, t.platform, m.text, m.drafted_by,
                          m.approved_by, m.sent_at
                     FROM comment_messages m JOIN comment_threads t ON t.id = m.thread_id
                    WHERE t.content_item_id = ? AND m.direction = 'out'
                    ORDER BY m.id""",
                (item_id,),
            ).fetchall()
            n_reply = len(rows)
            for r in rows:
                _add(
                    "reply",
                    r["sent_at"],
                    message_id=r["message_id"],
                    thread_id=r["thread_id"],
                    platform=r["platform"],
                    text=r["text"],
                    drafted_by=r["drafted_by"],
                    approved_by=r["approved_by"],
                    sent=bool(r["sent_at"]),
                )

        # 6. metrics
        n_metrics = 0
        if table_exists(conn, "metrics_snapshots"):
            rows = conn.execute(
                """SELECT id AS snapshot_id, platform, source, fetched_at, payload
                     FROM metrics_snapshots WHERE content_item_id = ?
                    ORDER BY fetched_at, id""",
                (item_id,),
            ).fetchall()
            rows = [
                r for r in rows if ontology.is_trusted_source(r["source"], r["platform"])
            ]
            n_metrics = len(rows)
            for r in rows:
                payload = _payload_dict(r["payload"])
                _add(
                    "metrics",
                    r["fetched_at"],
                    snapshot_id=r["snapshot_id"],
                    platform=r["platform"],
                    source=r["source"],
                    status=payload.get("status"),
                    metrics=payload.get("metrics"),
                )

        # 7. note
        n_note = 0
        if table_exists(conn, "content_notes"):
            rows = conn.execute(
                """SELECT id AS note_id, kind, note, confidence, expires_at, created_at
                     FROM content_notes WHERE content_item_id = ?
                    ORDER BY created_at, id""",
                (item_id,),
            ).fetchall()
            n_note = len(rows)
            for r in rows:
                note = store.decode_json(r["note"])
                _add(
                    "note",
                    r["created_at"],
                    note_id=r["note_id"],
                    kind=r["kind"],
                    note=note,
                    confidence=r["confidence"],
                    expires_at=r["expires_at"],
                )
    finally:
        conn.close()

    def _sort_key(ev):
        ep = _epoch(ev.get("at"))
        return (ep is None, ep if ep is not None else 0.0, str(ev.get("at") or ""), ev["seq"])

    events.sort(key=_sort_key)
    total = len(events)
    counts = {
        "events": total,
        "comments": n_comment,
        "replies": n_reply,
        "distributions": sum(1 for e in events if e["type"] == "distribution"),
        "metrics": n_metrics,
        "notes": n_note,
    }
    truncated = total > limit
    events = events[:limit]
    return {
        "version": REPLAY_VERSION,
        "item": item,
        "counts": counts,
        "events": events,
        "limit": limit,
        "truncated": truncated,
    }