"""已发布内容批量同步（add-video-content-sync）。

遍历 published-family（published / engaging / analyzed / learned）content_item 的分发记录，
对每条带 url 的分发按需抓评论与指标并落库：
- 评论：fetchers.fetch_comments → collect.collect_comments（按 platform + platform_comment_id 幂等）
- 指标：fetchers.fetch_metrics → collect.collect_metrics（source=fetch:<platform>，同 item+platform+UTC 日覆盖）

默认沿用抓取开关 VAAS_PLATFORM_FETCH（关闭 → ok=false error=fetch_disabled，不触网、不落库）。
单条失败不中断整批；某平台出现 login_required / platform_paused 后，同平台剩余目标（含同目标剩余 kind）
标记 skipped 不再重复调用。只读编排，不新增表、不改 schema。
"""

import json
from datetime import datetime, timezone

from ..db import database
from . import collect, fetchers
from .attribution import PUBLISHED_STATUSES
from .store import table_exists

MAX_LIMIT = 100
MAX_IF_DUE_HOURS = 168
HISTORY_DEFAULT_LIMIT = 20
HISTORY_MAX_LIMIT = 100
TERMINAL_PLATFORM_ERRORS = ("login_required", "platform_paused")


class SyncError(ValueError):
    """参数错误（code 与 ValueError 文案一致，供工具/控制台映射）。"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_options(content_item_id, platform, limit, comments, metrics, if_due_hours=None):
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
    if if_due_hours is not None and (
        isinstance(if_due_hours, bool)
        or not isinstance(if_due_hours, int)
        or if_due_hours < 1
        or if_due_hours > MAX_IF_DUE_HOURS
    ):
        raise SyncError("invalid_if_due_hours")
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


def _to_epoch(ts):
    """ISO 时间串 → epoch 秒；不可解析 → None。"""
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _last_full_run():
    """最近一次全量同步（无过滤、评论+指标都开）的运行行；无表/无行 → None。"""
    try:
        conn = database.get_connection()
        try:
            if not table_exists(conn, "sync_runs"):
                return None
            row = conn.execute(
                "SELECT id, ok, error, finished_at, failed, skipped, targets FROM sync_runs"
                " WHERE filter_item IS NULL AND filter_platform IS NULL"
                "   AND comments = 1 AND metrics = 1"
                " ORDER BY id DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
        return dict(row) if row is not None else None
    except Exception:  # noqa: BLE001 - 旁路读，表缺失/DB 异常不阻断同步
        return None


def _record_run(started_at, trigger, content_item_id, platform, limit, comments, metrics,
                result, finished_at=None) -> int | None:
    """把一次同步执行写入 sync_runs；写失败吞掉返回 None（不拖垮同步主路径）。"""
    trigger_name = trigger.strip()[:24] if isinstance(trigger, str) and trigger.strip() else "tool"
    finished = finished_at or _utc_now()
    ok = bool(result.get("ok"))
    try:
        conn = database.get_connection()
        try:
            if not table_exists(conn, "sync_runs"):
                return None
            cur = conn.execute(
                "INSERT INTO sync_runs ("
                " started_at, finished_at, trigger, ok, error, filter_item, filter_platform,"
                " limit_n, comments, metrics, targets, succeeded, failed, skipped,"
                " skipped_platforms, totals, results"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    started_at or finished,
                    finished,
                    trigger_name,
                    1 if ok else 0,
                    result.get("error"),
                    content_item_id,
                    platform,
                    limit,
                    1 if comments else 0,
                    1 if metrics else 0,
                    int(result.get("targets") or 0),
                    int(result.get("succeeded") or 0),
                    int(result.get("failed") or 0),
                    int(result.get("skipped") or 0),
                    json.dumps(result.get("skipped_platforms") or {}, ensure_ascii=False),
                    json.dumps(result.get("totals") or {}, ensure_ascii=False),
                    json.dumps(result.get("results") or [], ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return None


def _failure_summaries(results) -> list[dict]:
    out = []
    if not isinstance(results, list):
        return out
    for row in results:
        if not isinstance(row, dict):
            continue
        if row.get("ok") is True and not row.get("skipped"):
            continue
        errors = []
        if row.get("skipped"):
            errors.append(row.get("error") or "skipped")
        else:
            for kind in ("comments", "metrics"):
                detail = row.get(kind)
                if isinstance(detail, dict) and not detail.get("ok"):
                    errors.append(f"{kind}:{detail.get('error') or 'failed'}")
        out.append({
            "slug": row.get("slug"),
            "content_item_id": row.get("content_item_id"),
            "platform": row.get("platform"),
            "url": row.get("url"),
            "skipped": bool(row.get("skipped")),
            "errors": errors,
        })
    return out


def _json_obj(raw, default):
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed
        except ValueError:
            return default
    return default


def list_sync_runs(limit=HISTORY_DEFAULT_LIMIT) -> dict:
    """同步运行记录读面（新→旧）；返回 {ok, version, generated_at, total, count, latest, runs}。"""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > HISTORY_MAX_LIMIT:
        raise ValueError("invalid_limit")
    base = {
        "ok": True,
        "version": 1,
        "generated_at": _utc_now(),
        "total": 0,
        "count": 0,
        "latest": None,
        "runs": [],
    }
    try:
        conn = database.get_connection()
        try:
            if not table_exists(conn, "sync_runs"):
                return base
            total = int(conn.execute("SELECT COUNT(*) AS c FROM sync_runs").fetchone()["c"])
            rows = conn.execute(
                "SELECT * FROM sync_runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 读面异常按空历史返回
        return base

    runs = []
    for r in rows:
        d = dict(r)
        results = _json_obj(d.get("results"), [])
        runs.append({
            "id": d["id"],
            "started_at": d.get("started_at"),
            "finished_at": d.get("finished_at"),
            "trigger": d.get("trigger") or "tool",
            "ok": bool(d.get("ok")),
            "error": d.get("error"),
            "filter": {
                "content_item_id": d.get("filter_item"),
                "platform": d.get("filter_platform"),
            },
            "limit": d.get("limit_n"),
            "comments": bool(d.get("comments")),
            "metrics": bool(d.get("metrics")),
            "targets": int(d.get("targets") or 0),
            "succeeded": int(d.get("succeeded") or 0),
            "failed": int(d.get("failed") or 0),
            "skipped": int(d.get("skipped") or 0),
            "skipped_platforms": _json_obj(d.get("skipped_platforms"), {}),
            "totals": _json_obj(d.get("totals"), {}),
            "failures": _failure_summaries(results),
        })
    base.update({"total": total, "count": len(runs), "latest": runs[0] if runs else None,
                 "runs": runs})
    return base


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
                   metrics=True, if_due_hours=None, trigger="tool") -> dict:
    """同步已发布内容的评论与指标（工具层/控制台/CLI 的薄封装入口，见模块说明）。"""
    started_at = _utc_now()
    limit = _validate_options(
        content_item_id, platform, limit, comments, metrics, if_due_hours=if_due_hours
    )
    available = list(fetchers.FETCH_PLATFORMS)
    if platform is not None and platform not in available:
        return {
            "ok": False,
            "error": "unknown_platform",
            "available": available,
            "message": f"不支持的平台 {platform}；可抓取：{', '.join(available)}",
        }
    resolved_input = None
    if content_item_id is not None:
        conn = database.get_connection()
        try:
            row = None
            if table_exists(conn, "content_items"):
                row = conn.execute(
                    "SELECT id FROM content_items WHERE id = ? OR slug = ? LIMIT 1",
                    (content_item_id, content_item_id),
                ).fetchone()
        finally:
            conn.close()
        if row is None:
            return {"ok": False, "error": "not_found", "content_item_id": content_item_id}
        resolved_input = row["id"]

    # 日节奏去重：最近 if_due_hours 小时内已有「全部成功」同步 → 不触网、不记新行
    if if_due_hours is not None:
        last = _last_full_run()
        clean = (
            last is not None
            and bool(last.get("ok"))
            and last.get("error") is None
            and int(last.get("failed") or 0) == 0
            and int(last.get("skipped") or 0) == 0
            and int(last.get("targets") or 0) > 0
        )
        last_ep = _to_epoch(last.get("finished_at")) if clean else None
        now_ep = datetime.now(timezone.utc).timestamp()
        if last_ep is not None and 0 <= now_ep - last_ep < if_due_hours * 3600:
            return {
                "ok": True,
                "not_due": True,
                "reason": "already_synced",
                "last_run_id": last.get("id"),
                "last_run_at": last.get("finished_at"),
                "if_due_hours": if_due_hours,
            }

    if not fetchers.fetch_enabled():
        result = {"ok": False, "error": "fetch_disabled", "message": fetchers.DISABLED_MESSAGE}
        run_id = _record_run(
            started_at, trigger, resolved_input, platform, limit, comments, metrics, result
        )
        if run_id is not None:
            result["run_id"] = run_id
        return result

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

    out = {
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
    run_id = _record_run(
        started_at, trigger, resolved_id, platform, limit, comments, metrics, out
    )
    if run_id is not None:
        out["run_id"] = run_id
    return out
