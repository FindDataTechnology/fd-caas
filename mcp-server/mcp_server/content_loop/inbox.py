"""闸口待办读面（M8 / add-video-operator-inbox）。只读聚合，不写任何表。

四组：review（produced 待审片）/ confirm（reviewed 待确认发布）/ reply（pending_review 待审回复，
带最新未发送 out 草稿）/ escalated（已升级线索）；counts 为全量计数（不受 limit 截断）。
"""

from ..db import database
from .store import table_exists

INBOX_VERSION = 1
BUCKETS = ("review", "confirm", "reply", "escalated")
DEFAULT_LIMIT = 20
MIN_LIMIT = 1
MAX_LIMIT = 100
DEFAULT_LEAD_CATEGORIES = ("intent", "consult")


def normalize_limit(limit) -> int:
    if (
        isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit < MIN_LIMIT
        or limit > MAX_LIMIT
    ):
        raise ValueError("invalid_limit")
    return limit


def lead_categories() -> list:
    """线索分类：优先读 M6 reply-policy.json 的 lead_categories；任何异常回落默认值。"""
    try:
        from .reply import load_policy  # M6 尚未实现时 ImportError → 默认

        policy = load_policy()
        cats = policy.get("lead_categories")
        if isinstance(cats, list):
            return [str(c) for c in cats]
    except Exception:
        pass
    return list(DEFAULT_LEAD_CATEGORIES)


_REVIEW_SQL = (
    "SELECT id, slug, title, status, updated_at FROM content_items "
    "WHERE status = ? ORDER BY updated_at DESC, id ASC LIMIT ?"
)

_REPLY_SQL = """
SELECT t.id AS thread_id, t.content_item_id, t.platform, t.author, t.text, t.category,
       t.sentiment, t.last_seen_at,
       m.id AS message_id, m.text AS draft_text, m.drafted_by
  FROM comment_threads t
  LEFT JOIN comment_messages m ON m.id = (
        SELECT m2.id FROM comment_messages m2
         WHERE m2.thread_id = t.id AND m2.direction = 'out' AND m2.sent_at IS NULL
         ORDER BY m2.id DESC LIMIT 1)
 WHERE t.status = 'pending_review'
 ORDER BY t.last_seen_at DESC, t.id ASC LIMIT ?
"""

_REPLY_SQL_NO_MESSAGES = """
SELECT t.id AS thread_id, t.content_item_id, t.platform, t.author, t.text, t.category,
       t.sentiment, t.last_seen_at,
       NULL AS message_id, NULL AS draft_text, NULL AS drafted_by
  FROM comment_threads t
 WHERE t.status = 'pending_review'
 ORDER BY t.last_seen_at DESC, t.id ASC LIMIT ?
"""

_ESCALATED_SQL = """
SELECT id AS thread_id, content_item_id, platform, author, text, category, sentiment, last_seen_at
  FROM comment_threads WHERE status = 'escalated'
 ORDER BY last_seen_at DESC, id ASC LIMIT ?
"""

_COUNTS_SQL = """
SELECT (SELECT COUNT(*) FROM content_items WHERE status = 'produced')  AS review,
       (SELECT COUNT(*) FROM content_items WHERE status = 'reviewed')  AS confirm,
       (SELECT COUNT(*) FROM comment_threads WHERE status = 'pending_review') AS reply,
       (SELECT COUNT(*) FROM comment_threads WHERE status = 'escalated')      AS escalated
"""


def build_inbox(limit=DEFAULT_LIMIT) -> dict:
    limit = normalize_limit(limit)
    conn = database.get_connection()
    try:
        has_items = table_exists(conn, "content_items")
        has_threads = table_exists(conn, "comment_threads")
        has_msgs = table_exists(conn, "comment_messages")

        review, confirm, reply, escalated = [], [], [], []
        if has_items:
            review = [dict(r) for r in conn.execute(_REVIEW_SQL, ("produced", limit))]
            confirm = [dict(r) for r in conn.execute(_REVIEW_SQL, ("reviewed", limit))]
        if has_threads:
            reply_sql = _REPLY_SQL if has_msgs else _REPLY_SQL_NO_MESSAGES
            reply = [dict(r) for r in conn.execute(reply_sql, (limit,))]
            escalated = [dict(r) for r in conn.execute(_ESCALATED_SQL, (limit,))]

        if has_items and has_threads:
            row = conn.execute(_COUNTS_SQL).fetchone()
            counts = {k: int(row[k] or 0) for k in BUCKETS}
        else:
            counts = {k: 0 for k in BUCKETS}
            if has_items:
                counts["review"] = conn.execute(
                    "SELECT COUNT(*) FROM content_items WHERE status = 'produced'"
                ).fetchone()[0]
                counts["confirm"] = conn.execute(
                    "SELECT COUNT(*) FROM content_items WHERE status = 'reviewed'"
                ).fetchone()[0]
            if has_threads:
                counts["reply"] = conn.execute(
                    "SELECT COUNT(*) FROM comment_threads WHERE status = 'pending_review'"
                ).fetchone()[0]
                counts["escalated"] = conn.execute(
                    "SELECT COUNT(*) FROM comment_threads WHERE status = 'escalated'"
                ).fetchone()[0]

        lead_set = set(lead_categories())
        for row in reply:
            row["lead"] = row.get("category") in lead_set

        return {
            "version": INBOX_VERSION,
            "counts": counts,
            "review": review,
            "confirm": confirm,
            "reply": reply,
            "escalated": escalated,
        }
    finally:
        conn.close()