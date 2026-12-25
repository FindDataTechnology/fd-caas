"""content_items 台账写读面（M1 add-video-content-loop）。

- create_item / get_item / list_items / update_item / distributions_for_slug
- 只读写 data/vaas.db（VAAS_DB_PATH 可覆盖）；表缺失（旧库还没跑 init_schema）视同没有数据，不抛 OperationalError。
"""

import json
import uuid
from datetime import datetime, timezone

from ..db import database
from .state import CONTENT_STATUSES, validate_transition

JSON_FIELDS = ("source_evidence", "script", "storyboard", "review", "variants", "engagement")
DEFAULT_LIST_LIMIT = 20
MAX_LIMIT = 200


def utc_now() -> str:
    """当前 UTC 时间（ISO 8601，秒精度，带 +00:00 偏移）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_limit(limit, default=DEFAULT_LIST_LIMIT, cap=MAX_LIMIT) -> int:
    """limit 校验：None → default；非正整数 / bool → ValueError("invalid_limit")；超 cap 收敛到 cap。"""
    if limit is None:
        return default
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("invalid_limit")
    return min(limit, cap)


def table_exists(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def decode_json(value):
    """JSON 列解码：None → None；坏了原样返回字符串。"""
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _encode_json_field(field: str, value):
    """JSON 字段落库编码：dict/list → dump；JSON str → 校验后规范化；None → None。"""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise ValueError(f"invalid_json:{field}") from exc
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    raise ValueError(f"invalid_json:{field}")


def _decode_row(row) -> dict:
    item = dict(row)
    for field in JSON_FIELDS:
        if field in item:
            item[field] = decode_json(item[field])
    return item


def distributions_for_slug(conn, slug):
    """distribution ⨝ assets 按 slug 取分发记录（M1 读面口径）。"""
    if not slug:
        return []
    if not (table_exists(conn, "distribution") and table_exists(conn, "assets")):
        return []
    rows = conn.execute(
        """SELECT d.platform, d.url, d.status, d.recipient, d.published_at
             FROM distribution d JOIN assets a ON a.id = d.asset_id
            WHERE a.slug = ? ORDER BY d.id""",
        (slug,),
    ).fetchall()
    return [dict(r) for r in rows]


def create_item(title, slug=None, campaign=None, source_evidence=None, script=None,
                storyboard=None) -> dict:
    """新建一条 content_item（status 固定 idea）；返回整行（JSON 列已解码）。"""
    if title is None or not str(title).strip():
        raise ValueError("title_required")
    item_id = "ci-" + uuid.uuid4().hex[:12]
    now = utc_now()
    conn = database.get_connection()
    try:
        if slug is not None:
            dup = conn.execute(
                "SELECT 1 FROM content_items WHERE slug = ?", (slug,)
            ).fetchone()
            if dup is not None:
                raise ValueError(f"slug_exists: {slug}")
        conn.execute(
            "INSERT INTO content_items (id, slug, title, campaign, status,"
            " source_evidence, script, storyboard, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                item_id, slug, title, campaign, "idea",
                _encode_json_field("source_evidence", source_evidence),
                _encode_json_field("script", script),
                _encode_json_field("storyboard", storyboard),
                now, now,
            ),
        )
    finally:
        conn.close()
    return get_item(item_id)


def get_item(item_id_or_slug):
    """按 id 或 slug 取一条 content_item：JSON 列解码 + distributions；找不到返回 None。"""
    conn = database.get_connection()
    try:
        if not table_exists(conn, "content_items"):
            return None
        row = conn.execute(
            "SELECT * FROM content_items WHERE id = ? OR slug = ? LIMIT 1",
            (item_id_or_slug, item_id_or_slug),
        ).fetchone()
        if row is None:
            return None
        item = _decode_row(row)
        item["distributions"] = distributions_for_slug(conn, item.get("slug"))
        return item
    finally:
        conn.close()


def list_items(status=None, campaign=None, limit=DEFAULT_LIST_LIMIT) -> list:
    """按 updated_at DESC, id ASC 列 content_item（可按 status / campaign 过滤）。"""
    limit = normalize_limit(limit, default=DEFAULT_LIST_LIMIT)
    conn = database.get_connection()
    try:
        if not table_exists(conn, "content_items"):
            return []
        sql = "SELECT * FROM content_items"
        where, args = [], []
        if status is not None:
            where.append("status = ?")
            args.append(status)
        if campaign is not None:
            where.append("campaign = ?")
            args.append(campaign)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY updated_at DESC, id ASC LIMIT ?"
        args.append(limit)
        rows = conn.execute(sql, args).fetchall()
        return [_decode_row(r) for r in rows]
    finally:
        conn.close()


def update_item(item_id, status=None, title=None, campaign=None, source_evidence=None,
                script=None, storyboard=None, review=None, variants=None,
                engagement=None) -> dict:
    """更新 content_item（item_id 可为 id 或 slug）。

    status 非空时先校验状态机跃迁（非法抛 ValueError，不写库）；任何字段更新刷新 updated_at；
    全部参数为空视为只读，不改库。
    """
    conn = database.get_connection()
    try:
        if not table_exists(conn, "content_items"):
            raise ValueError("not_found")
        row = conn.execute(
            "SELECT * FROM content_items WHERE id = ? OR slug = ? LIMIT 1",
            (item_id, item_id),
        ).fetchone()
        if row is None:
            raise ValueError("not_found")
        current = dict(row)

        if status is not None:
            if status not in CONTENT_STATUSES:
                raise ValueError(
                    f"未知状态：{status}；允许的状态：{'/'.join(CONTENT_STATUSES)}"
                )
            validate_transition(current["status"], status)   # 先校验跃迁再写库

        sets, args = [], []
        if status is not None:
            sets.append("status = ?")
            args.append(status)
        if title is not None:
            sets.append("title = ?")
            args.append(title)
        if campaign is not None:
            sets.append("campaign = ?")
            args.append(campaign)
        for field, value in (("source_evidence", source_evidence), ("script", script),
                             ("storyboard", storyboard), ("review", review),
                             ("variants", variants), ("engagement", engagement)):
            if value is not None:
                sets.append(f"{field} = ?")
                args.append(_encode_json_field(field, value))
        if not sets:
            return get_item(current["id"])

        now = utc_now()
        old_updated = current.get("updated_at")
        if old_updated and str(old_updated) > now:
            now = str(old_updated)   # updated_at 单调不减
        sets.append("updated_at = ?")
        args.append(now)
        args.append(current["id"])
        conn.execute(
            f"UPDATE content_items SET {', '.join(sets)} WHERE id = ?", args
        )
    finally:
        conn.close()
    return get_item(current["id"])