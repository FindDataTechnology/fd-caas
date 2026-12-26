"""已发布内容批量同步（add-video-content-sync）。

遍历 published-family（published / engaging / analyzed / learned）content_item 的分发记录，
对每条带 url 的分发按需抓评论与指标并落库：
- 评论：fetchers.fetch_comments → collect.collect_comments（按 platform + platform_comment_id 幂等）
- 指标：fetchers.fetch_metrics → collect.collect_metrics（source=fetch:<platform>，同 item+platform+UTC 日覆盖）

默认沿用抓取开关 VAAS_PLATFORM_FETCH（关闭 → ok=false error=fetch_disabled，不触网、不落库）。
单条失败不中断整批；某平台出现 login_required / platform_paused 后，同平台剩余目标（含同目标剩余 kind）
标记 skipped 不再重复调用。只读编排，不新增表、不改 schema。
"""

from datetime import datetime, timezone

from ..db import database
from . import collect, fetchers
from .attribution import PUBLISHED_STATUSES
from .store import table_exists

MAX_LIMIT = 100
TERMINAL_PLATFORM_ERRORS = ("login_required", "platform_paused")


class SyncError(ValueError):
    """参数错误（code 与 ValueError 文案一致，供工具/控制台映射）。"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_options(content_item_id, platform, limit, comments, metrics):
    if limit is None:
        limit = 20
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0 or limit > MAX_LIMIT:
        raise SyncError("invalid_limit")
    if not isinstance(comments, bool) or not isinstance(metrics, bool):
        raise SyncError("invalid_kinds")
    if not comments and not metrics:
        raise SyncError("no_kinds")
    if platform is not None and (not isinstance(platform, str) or not platform.strip()):
        raise SyncError("invalid_platform")
    return limit


def list_sync_targets(content_item_id=None, platform=None) -> tuple[list[dict], str | None]:
    """枚举待同步分发目标：返回 (targets, resolved_item_id)。

    content_item_id 传 id 或 slug；传了但找不到 → ([], None) 由调用方报 not_found。
    只取 published / engaging / analyzed / learned 且 distribution.url 非空的行；按
    (content_item_id, platform, url) 去重，保持 SQL 顺序。
    """
    resolved_id = None
    if content_item_id is not None:
        conn = database.get_connection()
        try:
            if not table_exists(conn, "content_items"):
                return [], None
            row = conn.execute(
                "SELECT id FROM content_items WHERE id = ? OR slug = ? LIMIT 1",
                (content_item_id, content_item_id),
            ).fetchone()
            if row is None:
                return [], None
            resolved_id = row["id"]
        finally:
            conn.close()

    conn = database.get_connection()
    try:
        if not all(
            table_exists(conn, name) for name in ("content_items", "assets", "distribution")
        ):
            return [], resolved_id
        marks = ",".join("?" for _ in PUBLISHED_STATUSES)
        sql = (
            "SELECT ci.id AS content_item_id, ci.slug AS slug, ci.status AS status,"
            "       d.platform AS platform, d.url AS url,"
            "       d.status AS distribution_status"
            "  FROM content_items ci"
            "  JOIN assets a ON a.slug = ci.slug"
            "  JOIN distribution d ON d.asset_id = a.id"
            f" WHERE ci.status IN ({marks})"
            "   AND d.url IS NOT NULL AND TRIM(d.url) != ''"
        )
        args = list(PUBLISHED_STATUSES)
        if resolved_id is not None:
            sql += " AND ci.id = ?"
            args.append(resolved_id)
        if platform is not None:
            sql += " AND d.platform = ?"
            args.append(platform)
        sql += " ORDER BY ci.updated_at DESC, ci.id ASC, d.id ASC"
        rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()

    targets, seen = [], set()
    for row in rows:
        key = (row["content_item_id"], row["platform"], str(row["url"]).strip())
        if key in seen:
            continue
        seen.add(key)
        row["url"] = str(row["url"]).strip()
        targets.append(row)
    return targets, resolved_id


def _comments_result(content_item_id, platform, url, limit) -> dict:
    fetched = fetchers.fetch_comments(platform, url, limit=limit)
    if not fetched.get("ok"):
        return {
            "ok": False,
            "error": fetched.get("error"),
            "message": fetched.get("message"),
        }
    collected = collect.collect_comments(content_item_id, platform, fetched["raw"])
    if not collected.get("ok"):
        out = {"ok": False, "error": collected.get("error")}
        if collected.get("missing"):
            out["missing"] = collected["missing"]
        return out
    return {
        "ok": True,
        "seen": collected["seen"],
        "inserted": collected["inserted"],
        "updated": collected["updated"],
    }


def _metrics_result(content_item_id, platform, url) -> dict:
    fetched = fetchers.fetch_metrics(platform, url)
    if not fetched.get("ok"):
        return {
            "ok": False,
            "error": fetched.get("error"),
            "message": fetched.get("message"),
        }
    collected = collect.collect_metrics(
        content_item_id, platform, fetched["raw"], source=f"fetch:{platform}",
    )
    if not collected.get("ok"):
        out = {
            "ok": False,
            "status": collected.get("status"),
            "snapshot_id": collected.get("snapshot_id"),
            "error": collected.get("error"),
        }
        return out
    return {
        "ok": True,
        "status": collected.get("status"),
        "snapshot_id": collected.get("snapshot_id"),
        "metrics": collected.get("metrics"),
    }


def sync_published(content_item_id=None, platform=None, limit=20, comments=True,
                   metrics=True) -> dict:
    """同步已发布内容的评论与指标（工具层薄封装入口，见模块说明）。"""
    limit = _validate_options(content_item_id, platform, limit, comments, metrics)
    available = list(fetchers.FETCH_PLATFORMS)
    if platform is not None and platform not in available:
        return {
            "ok": False,
            "error": "unknown_platform",
            "available": available,
            "message": f"不支持的平台 {platform}；可抓取：{', '.join(available)}",
        }
    if content_item_id is not None:
        conn = database.get_connection()
        try:
            exists = table_exists(conn, "content_items") and conn.execute(
                "SELECT 1 FROM content_items WHERE id = ? OR slug = ? LIMIT 1",
                (content_item_id, content_item_id),
            ).fetchone() is not None
        finally:
            conn.close()
        if not exists:
            return {"ok": False, "error": "not_found", "content_item_id": content_item_id}

    if not fetchers.fetch_enabled():
        return {"ok": False, "error": "fetch_disabled", "message": fetchers.DISABLED_MESSAGE}

    targets, resolved_id = list_sync_targets(content_item_id=content_item_id, platform=platform)
    results = []
    skipped_platforms = {}
    succeeded = failed = skipped = 0
    totals = {
        "comments": {"ok": 0, "failed": 0, "seen": 0, "inserted": 0, "updated": 0},
        "metrics": {"ok": 0, "failed": 0},
    }

    for target in targets:
        item_id = target["content_item_id"]
        plat = target["platform"]
        url = target["url"]
        entry = {
            "content_item_id": item_id,
            "slug": target.get("slug"),
            "platform": plat,
            "url": url,
        }
        if plat in skipped_platforms:
            entry["ok"] = False
            entry["skipped"] = True
            entry["error"] = skipped_platforms[plat]
            if comments:
                entry["comments"] = {"ok": False, "skipped": True, "error": skipped_platforms[plat]}
                totals["comments"]["failed"] += 1
            if metrics:
                entry["metrics"] = {"ok": False, "skipped": True, "error": skipped_platforms[plat]}
                totals["metrics"]["failed"] += 1
            results.append(entry)
            skipped += 1
            continue

        def mark_terminal(result):
            err = result.get("error")
            if err in TERMINAL_PLATFORM_ERRORS and plat not in skipped_platforms:
                skipped_platforms[plat] = err

        if comments:
            result = _comments_result(item_id, plat, url, limit)
            entry["comments"] = result
            if result.get("ok"):
                totals["comments"]["ok"] += 1
                for key in ("seen", "inserted", "updated"):
                    totals["comments"][key] += int(result.get(key) or 0)
            else:
                totals["comments"]["failed"] += 1
                mark_terminal(result)
        if metrics:
            if plat in skipped_platforms:
                entry["metrics"] = {
                    "ok": False, "skipped": True, "error": skipped_platforms[plat],
                }
                totals["metrics"]["failed"] += 1
            else:
                result = _metrics_result(item_id, plat, url)
                entry["metrics"] = result
                if result.get("ok"):
                    totals["metrics"]["ok"] += 1
                else:
                    totals["metrics"]["failed"] += 1
                    mark_terminal(result)

        entry["ok"] = all(
            bool(entry.get(kind, {}).get("ok"))
            for kind in ("comments", "metrics") if kind in entry
        )
        if entry["ok"]:
            succeeded += 1
        else:
            failed += 1
        results.append(entry)

    return {
        "ok": True,
        "generated_at": _utc_now(),
        "filter": {"content_item_id": resolved_id, "platform": platform},
        "limit": limit,
        "comments": comments,
        "metrics": metrics,
        "targets": len(targets),
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "skipped_platforms": skipped_platforms,
        "totals": totals,
        "results": results,
    }