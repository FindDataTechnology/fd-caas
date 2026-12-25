"""content_items 台账读面（M1 子集：get_item + distributions）。

只读；表缺失（旧库还没跑 init_schema）视同没有数据，不抛 OperationalError。
"""

import json

from ..db import database

JSON_FIELDS = ("source_evidence", "script", "storyboard", "review", "variants", "engagement")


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
        item = dict(row)
        for field in JSON_FIELDS:
            if field in item:
                item[field] = decode_json(item[field])
        item["distributions"] = distributions_for_slug(conn, item.get("slug"))
        return item
    finally:
        conn.close()