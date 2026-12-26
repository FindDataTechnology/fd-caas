"""评论/指标幂等落库与查询（M1 add-video-content-loop）。

- collect_comments（engagement_collect 的落库层）/ upsert_comments / list_comments
- collect_metrics / query_metrics
- 采集失败结构化返回 ok=False（不抛异常、不写假数据）；metrics 失败写 status=error 行（metrics=null）。
"""

import json
import uuid

from ..db import database
from . import adapters, ontology
from .store import decode_json, normalize_limit, table_exists, utc_now

DEFAULT_COMMENT_LIMIT = 50
MAX_COMMENT_LIMIT = 200
DEFAULT_METRICS_LIMIT = 100
MAX_METRICS_LIMIT = 500


def _parse_raw(raw):
    """raw 接受 dict/list 或 JSON str；str 解析失败返回 (None, error_text)。"""
    if isinstance(raw, str):
        try:
            return json.loads(raw), None
        except ValueError as exc:
            return None, f"invalid_raw_json: {exc}"
    return raw, None


def _resolve_item_id(conn, content_item_id):
    row = conn.execute(
        "SELECT id FROM content_items WHERE id = ? OR slug = ? LIMIT 1",
        (content_item_id, content_item_id),
    ).fetchone()
    return row["id"] if row is not None else None


# ─── 评论 ────────────────────────────────────────────────────────────────────


def upsert_comments(conn, content_item_id, platform, rows, seen_at=None) -> dict:
    """把 canonical 评论行按 (platform, platform_comment_id) upsert 进 comment_threads。

    新行 first_seen_at = last_seen_at = seen_at；冲突行只刷新 last_seen_at / text / author / parent_id
    （first_seen_at 不变）。返回 {seen, inserted, updated}（按「是否已存在」统计）。
    """
    seen_at = seen_at or utc_now()
    inserted = updated = 0
    for row in rows:
        pcid = str(row["platform_comment_id"])
        exists = conn.execute(
            "SELECT 1 FROM comment_threads WHERE platform = ? AND platform_comment_id = ?",
            (platform, pcid),
        ).fetchone()
        conn.execute(
            "INSERT INTO comment_threads (id, content_item_id, platform, platform_comment_id,"
            " parent_id, author, text, first_seen_at, last_seen_at, status)"
            " VALUES (?,?,?,?,?,?,?,?,?, 'new')"
            " ON CONFLICT(platform, platform_comment_id) DO UPDATE SET"
            " last_seen_at=excluded.last_seen_at, text=excluded.text,"
            " author=excluded.author, parent_id=excluded.parent_id",
            (
                uuid.uuid4().hex, content_item_id, platform, pcid,
                row.get("parent_id"), row.get("author"), row.get("text"),
                seen_at, seen_at,
            ),
        )
        if exists is None:
            inserted += 1
        else:
            updated += 1
    return {"seen": len(rows), "inserted": inserted, "updated": updated}


def collect_comments(content_item_id, platform, raw, platform_post_id=None) -> dict:
    """engagement_collect 落库层：未注册平台 / 坏 payload / 找不到 item → {ok: False, ...}。"""
    if platform not in adapters.ADAPTERS:
        return {
            "ok": False,
            "error": "unknown_platform",
            "available": adapters.available_platforms(),
        }
    obj, parse_err = _parse_raw(raw)
    if parse_err is not None:
        return {"ok": False, "error": parse_err, "missing": []}
    try:
        rows = adapters.normalize_comments(platform, obj)
    except adapters.AdapterError as exc:
        return {"ok": False, "error": str(exc), "missing": exc.missing}

    conn = database.get_connection()
    try:
        item_id = _resolve_item_id(conn, content_item_id)
        if item_id is None:
            return {"ok": False, "error": "content_item_not_found"}
        result = upsert_comments(conn, item_id, platform, rows, seen_at=utc_now())
    finally:
        conn.close()
    return {
        "ok": True,
        "platform": platform,
        "seen": result["seen"],
        "inserted": result["inserted"],
        "updated": result["updated"],
    }


def list_comments(content_item_id=None, platform=None, category=None, status=None,
                  limit=DEFAULT_COMMENT_LIMIT) -> list:
    """按 first_seen_at DESC 列 comment_threads，可按 content_item / platform / category / status 过滤。"""
    limit = normalize_limit(limit, default=DEFAULT_COMMENT_LIMIT, cap=MAX_COMMENT_LIMIT)
    conn = database.get_connection()
    try:
        if not table_exists(conn, "comment_threads"):
            return []
        sql = "SELECT * FROM comment_threads"
        where, args = [], []
        if content_item_id is not None:
            where.append("content_item_id = ?")
            args.append(content_item_id)
        if platform is not None:
            where.append("platform = ?")
            args.append(platform)
        if category is not None:
            where.append("category = ?")
            args.append(category)
        if status is not None:
            where.append("status = ?")
            args.append(status)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY first_seen_at DESC, rowid DESC LIMIT ?"
        args.append(limit)
        rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ─── 指标 ────────────────────────────────────────────────────────────────────


def _upsert_snapshot(conn, content_item_id, platform, fetched_at, source, payload) -> int:
    """同一 (content_item_id, platform, UTC 日期) 只留一行：有则 UPDATE，无则 INSERT。"""
    day = str(fetched_at)[:10]
    payload_json = json.dumps(payload, ensure_ascii=False)
    row = conn.execute(
        "SELECT id FROM metrics_snapshots WHERE content_item_id = ? AND platform = ?"
        " AND substr(fetched_at, 1, 10) = ? ORDER BY id LIMIT 1",
        (content_item_id, platform, day),
    ).fetchone()
    if row is not None:
        conn.execute(
            "UPDATE metrics_snapshots SET fetched_at = ?, source = ?, payload = ? WHERE id = ?",
            (fetched_at, source, payload_json, row["id"]),
        )
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO metrics_snapshots (content_item_id, platform, fetched_at, source, payload)"
        " VALUES (?,?,?,?,?)",
        (content_item_id, platform, fetched_at, source, payload_json),
    )
    return int(cur.lastrowid)


def collect_metrics(content_item_id, platform, raw, source=None, fetched_at=None) -> dict:
    """metrics_collect 落库层：成功写 status=ok 快照；失败写 status=error（metrics=null）快照。

    source 缺省记为 ``manual:metrics_collect``（本体 trust_levels 认可的 manual:*）；
    调用方显式传入的来源原样落库，由本体 source_policy 在读面判定是否入统计。
    """
    fetched_at = fetched_at or utc_now()
    if source is None or not str(source).strip():
        source = "manual:metrics_collect"
    raw_obj, parse_err = _parse_raw(raw)
    error_text = None
    metrics = None
    if parse_err is not None:
        error_text = parse_err
    elif isinstance(raw_obj, dict) and raw_obj.get("status") == "error":
        error_text = str(raw_obj.get("error") or "platform_error")
    else:
        try:
            metrics = adapters.normalize_metrics(platform, raw_obj)
        except adapters.AdapterError as exc:
            error_text = str(exc)

    conn = database.get_connection()
    try:
        item_id = _resolve_item_id(conn, content_item_id)
        if item_id is None:
            return {
                "ok": False, "snapshot_id": None, "metrics": None,
                "status": "error", "error": "content_item_not_found",
            }
        if error_text is not None:
            payload = {"status": "error", "metrics": None, "error": error_text,
                       "platform": platform}
            if raw_obj is not None:
                payload["raw"] = raw_obj
            snapshot_id = _upsert_snapshot(
                conn, item_id, platform, fetched_at, source, payload)
            return {
                "ok": False, "snapshot_id": snapshot_id, "metrics": None,
                "status": "error", "error": error_text,
            }
        payload = {"status": "ok", "metrics": metrics, "raw": raw_obj, "platform": platform}
        snapshot_id = _upsert_snapshot(conn, item_id, platform, fetched_at, source, payload)
        return {
            "ok": True, "snapshot_id": snapshot_id, "metrics": metrics, "status": "ok",
        }
    finally:
        conn.close()


def query_metrics(content_item_id=None, platform=None, since=None, until=None,
                  limit=DEFAULT_METRICS_LIMIT) -> list:
    """按 fetched_at 升序列 metrics_snapshots（since/until 前缀匹配，含边界）。"""
    limit = normalize_limit(limit, default=DEFAULT_METRICS_LIMIT, cap=MAX_METRICS_LIMIT)
    conn = database.get_connection()
    try:
        if not table_exists(conn, "metrics_snapshots"):
            return []
        sql = "SELECT * FROM metrics_snapshots"
        where, args = [], []
        if content_item_id is not None:
            where.append("content_item_id = ?")
            args.append(content_item_id)
        if platform is not None:
            where.append("platform = ?")
            args.append(platform)
        if since is not None:
            where.append("substr(fetched_at, 1, ?) >= ?")
            args.extend([len(str(since)), str(since)])
        if until is not None:
            where.append("substr(fetched_at, 1, ?) <= ?")
            args.extend([len(str(until)), str(until)])
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY fetched_at ASC, id ASC LIMIT ?"
        args.append(limit)
        rows = conn.execute(sql, args).fetchall()
    finally:
        conn.close()

    out = []
    for r in rows:
        d = dict(r)
        payload = decode_json(d.get("payload"))
        if not isinstance(payload, dict):
            payload = {}
        status = ontology.source_status(d.get("source"), d["platform"])
        out.append({
            "id": d["id"],
            "content_item_id": d["content_item_id"],
            "platform": d["platform"],
            "fetched_at": d["fetched_at"],
            "source": d.get("source"),
            "source_trusted": status["trusted"],
            "source_reason": status["reason"],
            "status": payload.get("status", "error"),
            "metrics": payload.get("metrics"),
            "error": payload.get("error"),
        })
    return out