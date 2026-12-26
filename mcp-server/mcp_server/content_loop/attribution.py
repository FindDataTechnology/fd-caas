"""归因 v0（M2 / add-video-content-attribution）：确定性规则 → content_notes(kind='lesson')。

只读 metrics_snapshots / comment_threads → 三条确定性规则（A 平台对比 / B 头部内容 / C 评论量）
→ upsert content_notes（id 确定 → 幂等）。不调 LLM、不联网。

归因纪律：样本 < min_items 不产出（insufficient_sample）；每条 lesson 带 evidence / confidence /
sample_size，observation 含「相关（小样本，非因果）」；confidence 封顶 0.5；expires_at = now + ttl_days。
"""

import json
import statistics
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

from . import ontology

PUBLISHED_STATUSES = ("published", "engaging", "analyzed", "learned")
METRIC_KEYS = ("views", "likes", "comments", "collects", "shares")
RELATED_PHRASE = "相关（小样本，非因果）"
MAX_CONFIDENCE = 0.5


def _payload(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _is_ok_snapshot(payload) -> bool:
    if not isinstance(payload, Mapping) or payload.get("status") != "ok":
        return False
    m = payload.get("metrics")
    if not isinstance(m, Mapping):
        return False
    for k in METRIC_KEYS:
        v = m.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return False
    return True


def engagement_rate(metrics) -> float | None:
    """互动率 = (likes + comments + collects + shares) / views；views <= 0 → None。"""
    views = metrics["views"]
    if views <= 0:
        return None
    return (metrics["likes"] + metrics["comments"] + metrics["collects"] + metrics["shares"]) / views


def _parse_now(now) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now
    if isinstance(now, str):
        dt = datetime.fromisoformat(now.strip().replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    raise ValueError("invalid_now")


def select_eligible_items(conn, min_days: int = 2) -> list[dict]:
    """已发布且 ≥ min_days 个不同 UTC 日 ok 快照的 content_items（按 id 升序）。"""
    placeholders = ",".join("?" for _ in PUBLISHED_STATUSES)
    rows = conn.execute(
        f"SELECT * FROM content_items WHERE status IN ({placeholders})",
        PUBLISHED_STATUSES,
    ).fetchall()
    eligible = []
    for row in rows:
        snaps = conn.execute(
            "SELECT platform, source, fetched_at, payload FROM metrics_snapshots"
            " WHERE content_item_id=? ORDER BY fetched_at ASC, id ASC",
            (row["id"],),
        ).fetchall()
        ok_rows = [
            s for s in snaps
            if ontology.is_trusted_source(s["source"], s["platform"])
            and _is_ok_snapshot(_payload(s["payload"]))
        ]
        days = sorted({str(s["fetched_at"])[:10] for s in ok_rows if s["fetched_at"]})
        if len(days) < min_days:
            continue
        eligible.append({
            "id": row["id"],
            "slug": row["slug"],
            "title": row["title"],
            "status": row["status"],
            "days": days,
            "n_ok": len(ok_rows),
        })
    eligible.sort(key=lambda it: it["id"])
    return eligible


def _latest_platform_rates(conn, item_id: str) -> dict:
    """每个平台最新一条 ok 快照的互动率（None 的平台不进 dict）。"""
    snaps = conn.execute(
        "SELECT platform, source, fetched_at, id, payload FROM metrics_snapshots"
        " WHERE content_item_id=? ORDER BY fetched_at ASC, id ASC",
        (item_id,),
    ).fetchall()
    latest_metrics = {}
    for s in snaps:
        if not ontology.is_trusted_source(s["source"], s["platform"]):
            continue
        payload = _payload(s["payload"])
        if not _is_ok_snapshot(payload):
            continue
        latest_metrics[s["platform"]] = payload["metrics"]
    out = {}
    for platform, metrics in latest_metrics.items():
        rate = engagement_rate(metrics)
        if rate is not None:
            out[platform] = rate
    return out


_UPSERT_SQL = (
    "INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at, created_at)"
    " VALUES (?, 'lesson', ?, ?, ?, ?, ?)"
    " ON CONFLICT(id) DO UPDATE SET"
    " kind=excluded.kind, content_item_id=excluded.content_item_id,"
    " note=excluded.note, confidence=excluded.confidence, expires_at=excluded.expires_at"
)


def derive_lessons(conn, min_items: int = 3, min_days: int = 2, ttl_days: int = 30,
                   now=None) -> dict:
    """确定性归因 v0：样本门 → 规则 A/B/C → upsert content_notes(kind='lesson')。"""
    now_dt = _parse_now(now)
    now_iso = now_dt.isoformat(timespec="seconds")
    expires_at = (now_dt + timedelta(days=ttl_days)).isoformat(timespec="seconds")

    eligible = select_eligible_items(conn, min_days)
    n = len(eligible)
    if n < min_items:
        return {
            "ok": False,
            "error": "insufficient_sample",
            "have": n,
            "need": min_items,
            "message": (
                f"insufficient_sample：eligible content_item {n} 条 < 需要 {min_items} 条"
                f"（每条 ≥{min_days} 天 ok 快照）；不产出 lesson"
            ),
        }

    sample_size = {"items": n, "days": min(len(it["days"]) for it in eligible)}
    confidence = round(min(MAX_CONFIDENCE, 0.1 * n), 2)

    per_item_platform = {}
    item_rates = {}
    for it in eligible:
        rates = _latest_platform_rates(conn, it["id"])
        per_item_platform[it["id"]] = rates
        if rates:
            item_rates[it["id"]] = sum(rates.values()) / len(rates)

    lessons = []  # [(id, note_kind, content_item_id, note_dict)]

    # ── 规则 A：平台对比 ──────────────────────────────────────────────────
    platform_rates = {}
    platform_items = {}
    for it in eligible:
        for platform, rate in per_item_platform[it["id"]].items():
            platform_rates.setdefault(platform, []).append(rate)
            platform_items.setdefault(platform, []).append(it["id"])
    platform_means = {
        p: round(sum(v) / len(v), 4) for p, v in platform_rates.items() if v
    }
    if len(platform_means) >= 2:
        names = sorted(platform_means)
        top = max(names, key=lambda p: (platform_means[p], p))
        low = min(names, key=lambda p: (platform_means[p], p))
        if platform_means[top] >= platform_means[low] * 1.2:
            n_top = len(platform_rates[top])
            observation = (
                f"平台 {top} 的平均互动率 {platform_means[top]:.1%}（{n_top} 条）"
                f"高于 {low} 的 {platform_means[low]:.1%}；{RELATED_PHRASE}"
            )
            note = {
                "kind": "format",
                "observation": observation,
                "evidence": {
                    "platform": top,
                    "mean_rate": platform_means[top],
                    "baseline": {"platform": low, "mean_rate": platform_means[low]},
                    "content_item_ids": sorted(platform_items[top]),
                },
                "sample_size": dict(sample_size),
                "confidence": confidence,
                "related_not_causal": True,
            }
            lessons.append((f"lesson-platform-{top}", "format", None, note))

    # ── 规则 B：头部内容 ──────────────────────────────────────────────────
    if item_rates:
        top_id = None
        for it in eligible:  # eligible 已按 id 升序 → 平手取 id 最小
            if it["id"] not in item_rates:
                continue
            if top_id is None or item_rates[it["id"]] > item_rates[top_id]:
                top_id = it["id"]
        top_item = next(it for it in eligible if it["id"] == top_id)
        top_rate = item_rates[top_id]
        median_rate = round(statistics.median(item_rates.values()), 4)
        title = top_item.get("title") or top_id
        observation = (
            f"样本内互动率最高：「{title}」{top_rate:.1%}（样本中位 {median_rate:.1%}）；{RELATED_PHRASE}"
        )
        note = {
            "kind": "topic",
            "observation": observation,
            "evidence": {
                "content_item_id": top_id,
                "engagement_rate": round(top_rate, 4),
                "median_rate": median_rate,
                "per_platform": {
                    p: round(r, 4) for p, r in sorted(per_item_platform[top_id].items())
                },
            },
            "sample_size": dict(sample_size),
            "confidence": confidence,
            "related_not_causal": True,
        }
        lessons.append((f"lesson-top-item-{top_id}", "topic", top_id, note))

    # ── 规则 C：评论量 ────────────────────────────────────────────────────
    ids = [it["id"] for it in eligible]
    placeholders = ",".join("?" for _ in ids)
    counts = {i: 0 for i in ids}
    for r in conn.execute(
        f"SELECT content_item_id, COUNT(*) AS c FROM comment_threads"
        f" WHERE content_item_id IN ({placeholders}) GROUP BY content_item_id",
        ids,
    ).fetchall():
        counts[r["content_item_id"]] = r["c"]
    total_comments = sum(counts.values())
    if total_comments > 0:
        top_id = None
        for i in ids:  # 升序 → 平手取 id 最小
            if top_id is None or counts[i] > counts[top_id]:
                top_id = i
        top_count = counts[top_id]
        mean_comments = total_comments / n
        if top_count >= max(2, 2 * mean_comments):
            top_item = next(it for it in eligible if it["id"] == top_id)
            title = top_item.get("title") or top_id
            observation = (
                f"「{title}」的评论数最多（{top_count} 条，样本均值 {mean_comments:.1f}）；"
                f"{RELATED_PHRASE}"
            )
            note = {
                "kind": "topic",
                "observation": observation,
                "evidence": {
                    "content_item_id": top_id,
                    "comments": top_count,
                    "mean_comments": round(mean_comments, 4),
                    "total_comments": total_comments,
                },
                "sample_size": dict(sample_size),
                "confidence": confidence,
                "related_not_causal": True,
            }
            lessons.append((f"lesson-comment-top-{top_id}", "topic", top_id, note))

    written = []
    for lesson_id, note_kind, content_item_id, note in lessons:
        conn.execute(
            _UPSERT_SQL,
            (lesson_id, content_item_id, json.dumps(note, ensure_ascii=False),
             confidence, expires_at, now_iso),
        )
        written.append({
            "id": lesson_id,
            "kind": note_kind,
            "content_item_id": content_item_id,
            "observation": note["observation"],
            "confidence": confidence,
            "expires_at": expires_at,
        })

    return {
        "ok": True,
        "written": len(written),
        "lessons": written,
        "sample_size": sample_size,
        "eligible_items": ids,
    }


def list_lessons(conn, content_item_id=None, valid_only: bool = True, limit: int = 50,
                 now=None) -> dict:
    """读回 content_notes(kind='lesson')；valid_only 过滤 expires_at <= now 的过期行。"""
    now_iso = _parse_now(now).isoformat(timespec="seconds")
    sql = "SELECT * FROM content_notes WHERE kind='lesson'"
    args = []
    if content_item_id is not None:
        sql += " AND content_item_id=?"
        args.append(content_item_id)
    sql += " ORDER BY created_at DESC, id ASC"
    rows = conn.execute(sql, args).fetchall()
    items = []
    for row in rows:
        note = _payload(row["note"])
        expires = row["expires_at"]
        expired = bool(expires) and str(expires) <= now_iso
        if valid_only and expired:
            continue
        items.append({
            "id": row["id"],
            "kind": "lesson",
            "content_item_id": row["content_item_id"],
            "note": note,
            "confidence": row["confidence"],
            "expires_at": expires,
            "created_at": row["created_at"],
            "expired": expired,
        })
    if limit is not None:
        items = items[:max(0, limit)]
    return {"items": items, "count": len(items)}