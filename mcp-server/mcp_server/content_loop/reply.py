"""回复闸：先审后发 + 白名单自动 + 限流 + 静音时段 + 全量审计（M6 add-video-reply-gate）。

- 策略文件：显式 path → 环境变量 VAAS_REPLY_POLICY → 仓根 scripts/policy/reply-policy.json → 默认值。
- 双闸默认关：always_review=true（总闸）且 auto_ok_categories=[]（白名单）；
  auto_ok 只在 always_review=false 且 category ∈ auto_ok_categories 时成立；never_reply 优先级最高。
- 发送走可注入 transport（get_transport / set_transport）；默认 transport 只做到登录态门 +
  明说 reply_transport_unavailable（真实平台 DOM 发送属后续适配器）。
- 每个决策点写 reply_log 一行（限流拒绝也留行）；限流按 action='sent' 的 1 小时滑窗计数。
"""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from ..db import database

CATEGORIES = ("consult", "intent", "correction", "negative", "spam", "other")
OUTCOMES = ("replied", "ignored", "escalated")
POLICY_ENV = "VAAS_REPLY_POLICY"
STATUS_PENDING_REVIEW = "pending_review"
STATUS_NEVER_REPLY = "never_reply"

DEFAULT_POLICY = {
    "always_review": True,
    "auto_ok_categories": [],
    "never_reply_categories": ["spam", "negative"],
    "lead_categories": ["intent", "consult"],
    "rate_limit": {"per_hour": 10},
    "quiet_hours": None,
}

_HM_RE = re.compile(r"^(\d{2}):(\d{2})$")


class ReplyError(Exception):
    """回复闸错误：带 code / message / details。"""

    def __init__(self, code, message="", details=None):
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.details = details or {}


# ─── 策略 ────────────────────────────────────────────────────────────────────


def default_policy_path() -> Path:
    return Path(__file__).resolve().parents[3] / "scripts" / "policy" / "reply-policy.json"


def load_policy(path=None) -> dict:
    """读策略并合并默认值；任何解析问题 → ReplyError("invalid_policy")。"""
    target = None
    if path is not None:
        target = Path(path)
    elif os.environ.get(POLICY_ENV):
        target = Path(os.environ[POLICY_ENV])
    else:
        default = default_policy_path()
        if default.exists():
            target = default

    data = {}
    if target is not None:
        try:
            data = json.loads(Path(target).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ReplyError("invalid_policy", f"策略文件不可读或不是合法 JSON：{target} ({exc})")
        if not isinstance(data, dict):
            raise ReplyError("invalid_policy", f"策略文件必须是 JSON 对象：{target}")

    merged = dict(DEFAULT_POLICY)
    merged["rate_limit"] = dict(DEFAULT_POLICY["rate_limit"])
    for key, value in data.items():
        if key == "rate_limit" and isinstance(value, dict):
            merged["rate_limit"] = {**DEFAULT_POLICY["rate_limit"], **value}
        else:
            merged[key] = value
    return merged


def category_action(policy: dict, category) -> str:
    """never_reply 优先；否则 always_review=false 且命中白名单才 auto_ok；其余 review。"""
    if category in (policy.get("never_reply_categories") or []):
        return "never_reply"
    if (not policy.get("always_review", True)) and category in (policy.get("auto_ok_categories") or []):
        return "auto_ok"
    return "review"


# ─── 时间 ────────────────────────────────────────────────────────────────────


def parse_now(now=None) -> datetime:
    """None → UTC now；datetime naive 视为 UTC；str → fromisoformat（Z→+00:00）。"""
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        dt = now
    elif isinstance(now, str):
        text = now.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            raise ReplyError("invalid_now", f"now 不是合法 ISO 时间：{now!r}")
    else:
        raise ReplyError("invalid_now", f"now 类型不支持：{type(now).__name__}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_hm(value) -> str:
    if not isinstance(value, str):
        raise ReplyError("invalid_policy", f"quiet_hours 时刻格式非法：{value!r}")
    m = _HM_RE.match(value.strip())
    if not m:
        raise ReplyError("invalid_policy", f"quiet_hours 时刻格式非法：{value!r}")
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh > 23 or mm > 59:
        raise ReplyError("invalid_policy", f"quiet_hours 时刻越界：{value!r}")
    return f"{hh:02d}:{mm:02d}"


def in_quiet_hours(policy: dict, dt: datetime) -> bool:
    """静音时段判定：用 dt 自身时区的钟点比较；跨午夜（start>end）用 or。"""
    quiet = policy.get("quiet_hours")
    if quiet is None:
        return False
    if not isinstance(quiet, dict):
        raise ReplyError("invalid_policy", "quiet_hours 必须是 null 或 {start,end}")
    start = _parse_hm(quiet.get("start"))
    end = _parse_hm(quiet.get("end"))
    hm = dt.strftime("%H:%M")
    if start <= end:
        return start <= hm < end
    return hm >= start or hm < end


# ─── 可注入 transport ────────────────────────────────────────────────────────


def _default_transport(platform, post_url, platform_comment_id, text, *, timeout=30) -> dict:
    """v0 默认 transport：先过登录态门，再明说未接真实发送（注入 set_transport 才可发）。"""
    from .fetchers import FetchError, load_account

    account = load_account(platform)  # 缺登录态 → FetchError("login_required")
    raise ReplyError(
        "reply_transport_unavailable",
        "v0 未接入真实平台发送（fd-vaas-engage 适配器后续接入）；请用 set_transport 注入",
        {"platform": platform, "account_file": account.get("account_file")},
    )


_transport = _default_transport


def get_transport():
    return _transport


def set_transport(fn):
    global _transport
    _transport = fn if fn is not None else _default_transport


# ─── 数据辅助 ────────────────────────────────────────────────────────────────


def _ts_iso(ts) -> str:
    if ts is None:
        return utc_iso(datetime.now(timezone.utc))
    if isinstance(ts, datetime):
        return utc_iso(ts)
    return str(ts)


def get_thread(conn, thread_id) -> Optional[dict]:
    row = conn.execute("SELECT * FROM comment_threads WHERE id = ?", (thread_id,)).fetchone()
    return dict(row) if row is not None else None


def insert_out_message(conn, thread_id, text, drafted_by) -> int:
    cur = conn.execute(
        "INSERT INTO comment_messages (thread_id, direction, text, drafted_by)"
        " VALUES (?, 'out', ?, ?)",
        (thread_id, text, drafted_by),
    )
    return int(cur.lastrowid)


def mark_thread_status(conn, thread_id, status) -> None:
    conn.execute("UPDATE comment_threads SET status = ? WHERE id = ?", (status, thread_id))


def write_audit(conn, *, thread, action, detail=None, ts=None) -> int:
    payload = None if detail is None else json.dumps(detail, ensure_ascii=False)
    thread = thread or {}
    cur = conn.execute(
        "INSERT INTO reply_log (thread_id, content_item_id, platform, action, detail, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (thread.get("id"), thread.get("content_item_id"), thread.get("platform"),
         action, payload, _ts_iso(ts)),
    )
    return int(cur.lastrowid)


def count_sent_last_hour(conn, ts: datetime) -> int:
    dt = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    since = utc_iso(dt - timedelta(hours=1))
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM reply_log WHERE action = 'sent' AND created_at >= ?",
        (since,),
    ).fetchone()
    return int(row["c"]) if row is not None else 0


def merge_engagement_outcome(conn, content_item_id, outcome, note, ts) -> None:
    row = conn.execute(
        "SELECT engagement FROM content_items WHERE id = ?", (content_item_id,)
    ).fetchone()
    if row is None:
        return
    try:
        eng = json.loads(row["engagement"]) if row["engagement"] else {}
    except (TypeError, ValueError):
        eng = {}
    if not isinstance(eng, dict):
        eng = {}
    eng["last_outcome"] = outcome
    eng["outcome_at"] = _ts_iso(ts)
    if note is not None:
        eng["note"] = note
    conn.execute(
        "UPDATE content_items SET engagement = ?, updated_at = ? WHERE id = ?",
        (json.dumps(eng, ensure_ascii=False), _ts_iso(ts), content_item_id),
    )


def _resolve_post_url(conn, thread: dict, url=None) -> Optional[str]:
    """显式 url → 否则该 content_item 的 distributions 中同平台第一条 url。"""
    if url:
        return url
    row = conn.execute(
        "SELECT d.url FROM distribution d JOIN assets a ON a.id = d.asset_id"
        " WHERE a.slug = (SELECT slug FROM content_items WHERE id = ?) AND d.platform = ?"
        " AND d.url IS NOT NULL AND d.url != '' ORDER BY d.id LIMIT 1",
        (thread.get("content_item_id"), thread.get("platform")),
    ).fetchone()
    return row["url"] if row is not None else None


# 保持 database 引用（测试可 monkeypatch database.DB_PATH）；连接统一走 get_connection。
_ = database