"""指标体系与周复盘（M11 / add-video-metrics-system）。只读、纯函数 + 读库投影。

- 四层 24 指标字典 metric_dictionary()
- 派生效果指标 derive_effect_metrics()（互动率等 5 率，views=0 不除零）
- 28 天基线带与阈值判定 evaluate_metric()
- Asia/Shanghai 自然周窗口 week_window() 与周复盘 weekly_review()
"""

import copy
import json
import math
import re
import statistics
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone

from ..db import database
from .store import decode_json, table_exists

METRICS_VERSION = 1
LAYERS = (
    ("output", "产出层"),
    ("quality", "质量层"),
    ("effect", "效果层"),
    ("loop", "闭环层"),
)
METRIC_KEYS = ("views", "likes", "comments", "collects", "shares")
DERIVED_KEYS = ("engagement_rate", "like_rate", "comment_rate", "collect_rate", "share_rate")
BASE_DAYS = 28
BAND = 0.30
RATE_ROUND = 4
PUBLISHED_STATUSES = ("published", "engaging", "analyzed", "learned")
FLOOR_EVIDENCE = 1.0
FLOOR_SNAPSHOT_OK = 0.9

CST = timezone(timedelta(hours=8))

KPI_SLOTS = (
    ("topics_picked", "立项选题", "scout", "个"),
    ("scripts_done", "脚本包", "writer", "份"),
    ("clips_rendered", "成片", "producer", "支"),
    ("issues_caught", "拦截", "reviewer", "处"),
    ("distributions_done", "分发", "publisher", "次"),
    ("replies_sent", "回复", "engager", "条"),
    ("leads_found", "线索", "engager", "条"),
    ("metrics_collected", "数据快照", "analyst", "条"),
    ("lessons_distilled", "复盘结论", "analyst", "条"),
)


def _m(key, name, layer, definition, unit, grain, window, sources, owner, polarity,
       threshold_policy, **extra):
    d = {
        "key": key,
        "name": name,
        "layer": layer,
        "definition": definition,
        "unit": unit,
        "grain": grain,
        "window": window,
        "sources": list(sources),
        "owner": owner,
        "polarity": polarity,
        "threshold_policy": threshold_policy,
    }
    d.update(extra)
    return d


_OUT_WINDOW = "自然日（Asia/Shanghai）"
_EFFECT_WINDOW = "窗口内每个 (item, platform) 取最新一条 ok 快照"
_EFFECT_SOURCES = ["metrics_snapshots.payload.metrics"]

METRIC_DEFS = [
    # ── 产出层 output（9 条，key / 顺序 / label / unit / role 与 M10 KPI_SLOTS 一致）──
    _m("topics_picked", "立项选题", "output",
       "`content_items` 中 created_at 在窗口内的行数", "个", "day", _OUT_WINDOW,
       ["content_items.created_at"], "scout", "higher", "record_only"),
    _m("scripts_done", "脚本包", "output",
       "`content_items` 中 script 非空且 updated_at 在窗口内的行数", "份", "day", _OUT_WINDOW,
       ["content_items.script", "content_items.updated_at"], "writer", "higher", "record_only"),
    _m("clips_rendered", "成片", "output",
       "`assets` 中 type='video' 且 created_at 在窗口内的行数", "支", "day", _OUT_WINDOW,
       ["assets(type='video').created_at"], "producer", "higher", "record_only"),
    _m("issues_caught", "拦截", "output",
       "`content_items` 中 review 为 dict、reviewed_at 在窗口内、且 passed is False 或 issues 非空的片数（按片计）",
       "处", "day", _OUT_WINDOW,
       ["content_items.review", "content_items.reviewed_at"], "reviewer", "higher", "record_only"),
    _m("distributions_done", "分发", "output",
       "`distribution` 中 published_at 在窗口内的行数", "次", "day", _OUT_WINDOW,
       ["distribution.published_at"], "publisher", "higher", "record_only"),
    _m("replies_sent", "回复", "output",
       "`comment_messages` 中 direction='out' 且 sent_at 在窗口内的行数", "条", "day", _OUT_WINDOW,
       ["comment_messages(direction='out').sent_at"], "engager", "higher", "record_only"),
    _m("leads_found", "线索", "output",
       "`reply_log` 中 action='record'、detail.outcome=='escalated' 且 created_at 在窗口内的行数",
       "条", "day", _OUT_WINDOW,
       ["reply_log(action='record', detail.outcome='escalated').created_at"], "engager", "higher",
       "record_only"),
    _m("metrics_collected", "数据快照", "output",
       "`metrics_snapshots` 中 payload.status=='ok' 且 fetched_at 在窗口内的行数", "条", "day",
       _OUT_WINDOW, ["metrics_snapshots(payload.status='ok').fetched_at"], "analyst", "higher",
       "record_only"),
    _m("lessons_distilled", "复盘结论", "output",
       "`content_notes` 中 kind='lesson' 且 created_at 在窗口内的行数", "条", "day", _OUT_WINDOW,
       ["content_notes(kind='lesson').created_at"], "analyst", "higher", "record_only"),
    # ── 效果层 effect（10 条 = 5 基础 + 5 派生）──
    _m("views", "播放量", "effect", "`metrics_snapshots.payload.metrics.views` 的取值", "次",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("likes", "点赞数", "effect", "`payload.metrics.likes` 的取值", "次",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("comments", "评论数", "effect", "`payload.metrics.comments` 的取值", "条",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("collects", "收藏数", "effect", "`payload.metrics.collects` 的取值", "次",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("shares", "转发数", "effect", "`payload.metrics.shares` 的取值", "次",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("engagement_rate", "互动率", "effect",
       "(likes + comments + collects + shares) / views（views<=0 → None）", "ratio",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("like_rate", "点赞率", "effect", "likes / views", "ratio",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("comment_rate", "评论率", "effect", "comments / views", "ratio",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("collect_rate", "收藏率", "effect", "collects / views", "ratio",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    _m("share_rate", "转发率", "effect", "shares / views", "ratio",
       "item × platform", _EFFECT_WINDOW, _EFFECT_SOURCES, "analyst", "higher", "baseline_band"),
    # ── 质量层 quality（3 条）──
    _m("evidence_coverage", "证据完整率", "quality",
       "带非空 source_evidence 的 content_items / 全部 content_items", "ratio",
       "as_of", "全量累计", ["content_items.source_evidence"], "scout", "higher", "floor",
       floor=FLOOR_EVIDENCE),
    _m("review_pass_rate", "审片通过率", "quality",
       "review.passed is True 的 / 有 review dict 的 content_items", "ratio",
       "as_of", "全量累计", ["content_items.review"], "reviewer", "higher", "record_only"),
    _m("snapshot_ok_rate", "快照成功率", "quality",
       "payload.status=='ok' 的快照 / 窗口内全部快照", "ratio",
       "week", "自然周", ["metrics_snapshots.payload", "metrics_snapshots.fetched_at"], "analyst",
       "higher", "floor", floor=FLOOR_SNAPSHOT_OK),
    # ── 闭环层 loop（2 条）──
    _m("snapshot_coverage", "快照覆盖率", "loop",
       "已发布（status ∈ PUBLISHED_STATUSES）content_items 中带 ≥1 条 ok 快照的占比", "ratio",
       "as_of", "全量累计", ["content_items.status", "metrics_snapshots"], "analyst", "higher",
       "baseline_band"),
    _m("lessons_active", "有效复盘结论", "loop",
       "kind='lesson' 的复盘结论里仍有效（note.expires_at 缺失或晚于 now）的条数；无 lesson 行 → None",
       "条", "as_of", "截至调用时", ["content_notes(kind='lesson').note"], "analyst", "higher",
       "record_only"),
]

_METRIC_INDEX = {d["key"]: d for d in METRIC_DEFS}

BY_LAYER = {"output": 9, "quality": 3, "effect": 10, "loop": 2}


def metric_dictionary() -> dict:
    """四层指标字典（纯函数，不读库，返回深拷贝）。"""
    return {
        "version": METRICS_VERSION,
        "layers": [{"key": k, "name": n} for k, n in LAYERS],
        "metrics": [copy.deepcopy(d) for d in METRIC_DEFS],
        "counts": {"total": len(METRIC_DEFS), "by_layer": dict(BY_LAYER)},
    }


def derive_effect_metrics(metrics) -> dict:
    """canonical 五键 → 五项基础值 + 五个派生率（views=0 → 五率 None）。"""
    if not isinstance(metrics, Mapping):
        raise ValueError("invalid_metrics")
    out = {}
    for key in METRIC_KEYS:
        if key not in metrics:
            raise ValueError("invalid_metrics")
        v = metrics[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("invalid_metrics")
        if not math.isfinite(v) or v < 0:
            raise ValueError("invalid_metrics")
        out[key] = v
    views = out["views"]
    if views == 0:
        for key in DERIVED_KEYS:
            out[key] = None
    else:
        out["engagement_rate"] = round(
            (out["likes"] + out["comments"] + out["collects"] + out["shares"]) / views, RATE_ROUND
        )
        out["like_rate"] = round(out["likes"] / views, RATE_ROUND)
        out["comment_rate"] = round(out["comments"] / views, RATE_ROUND)
        out["collect_rate"] = round(out["collects"] / views, RATE_ROUND)
        out["share_rate"] = round(out["shares"] / views, RATE_ROUND)
    return out


def evaluate_metric(metric_key, value, *, baseline_median=None, baseline_days=0) -> dict:
    """按指标字典的 threshold_policy 判 state。"""
    d = _METRIC_INDEX.get(metric_key)
    if d is None:
        raise ValueError("unknown_metric")
    policy = d["threshold_policy"]
    polarity = d["polarity"]
    band = None
    if value is None:
        state = "no_value"
    elif policy == "record_only":
        state = "no_policy"
    elif policy == "floor":
        state = "healthy" if value >= d.get("floor", 0) else "alert"
    elif policy == "baseline_band":
        if baseline_median is None or baseline_days < BASE_DAYS:
            state = "no_baseline"
        else:
            low = round(baseline_median * (1 - BAND), 4)
            high = round(baseline_median * (1 + BAND), 4)
            band = [low, high]
            if polarity == "higher":
                state = "alert" if value < low else ("above_baseline" if value > high else "healthy")
            else:
                state = "alert" if value > high else ("below_baseline" if value < low else "healthy")
    else:
        state = "no_policy"
    return {
        "metric": metric_key,
        "value": value,
        "state": state,
        "policy": policy,
        "polarity": polarity,
        "band": band,
        "baseline_median": baseline_median,
        "baseline_days": baseline_days,
    }


# ── 时间工具 ────────────────────────────────────────────────────────────────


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


def _parse_now(now) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now
    if isinstance(now, str):
        try:
            dt = datetime.fromisoformat(now.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("invalid_now")
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    raise ValueError("invalid_now")


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def week_window(anchor=None, now=None) -> dict:
    """Asia/Shanghai 自然周（周一 00:00 至下周一 00:00，左闭右开）。"""
    now_dt = _parse_now(now)
    today = now_dt.astimezone(CST).date()
    if anchor is None:
        anchor_date = today
        anchor_str = today.isoformat()
    else:
        if not isinstance(anchor, str) or not _DATE_RE.match(anchor):
            raise ValueError("invalid_day")
        try:
            anchor_date = date.fromisoformat(anchor)
        except ValueError:
            raise ValueError("invalid_day")
        anchor_str = anchor
    week_start = anchor_date - timedelta(days=anchor_date.weekday())
    week_end = week_start + timedelta(days=6)
    start_dt = datetime(week_start.year, week_start.month, week_start.day, tzinfo=CST)
    end_dt = start_dt + timedelta(days=7)
    return {
        "anchor": anchor_str,
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "window": {
            "start": start_dt.astimezone(timezone.utc).isoformat(),
            "end": end_dt.astimezone(timezone.utc).isoformat(),
        },
    }


# ── 周复盘用的读库辅助 ─────────────────────────────────────────────────────


def _in_window(t, start, end) -> bool:
    return t is not None and start <= t < end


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


def _script_non_empty(value) -> bool:
    """script 非空：dict/list 非空或非空 JSON 串；坏/空/null 不算。"""
    if isinstance(value, (dict, list)):
        return len(value) > 0
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            return False
        return isinstance(parsed, (dict, list)) and len(parsed) > 0
    return False


def _issues_non_empty(issues) -> bool:
    if issues is None:
        return False
    if isinstance(issues, str):
        return bool(issues.strip())
    if isinstance(issues, (list, dict)):
        return len(issues) > 0
    return bool(issues)


def _evidence_non_empty(value) -> bool:
    if value is None:
        return False
    if isinstance(value, (dict, list)):
        return len(value) > 0
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return False
        try:
            parsed = json.loads(s)
        except ValueError:
            return True
        if parsed is None:
            return False
        if isinstance(parsed, (dict, list, str)):
            return len(parsed) > 0
        return True
    return True


def _snapshot_metrics(payload):
    """合法 ok 快照 → 五项 canonical metrics；否则 None。"""
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return None
    m = payload.get("metrics")
    if not isinstance(m, dict):
        return None
    out = {}
    for k in METRIC_KEYS:
        v = m.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        if not math.isfinite(v) or v < 0:
            return None
        out[k] = v
    return out


def _engagement_rate(m) -> float | None:
    views = m["views"]
    if views <= 0:
        return None
    return round((m["likes"] + m["comments"] + m["collects"] + m["shares"]) / views, RATE_ROUND)


def _slot_counts(conn, start, end) -> dict:
    """九槽 (source_any, value) —— 口径照 M10 design §1.5（日窗 → 周窗同一张表）。"""
    res = {}

    # content_items 系三槽（topics_picked / scripts_done / issues_caught）
    if table_exists(conn, "content_items"):
        rows = conn.execute(
            "SELECT created_at, updated_at, script, review FROM content_items"
        ).fetchall()
        source_any = len(rows) > 0
        res["topics_picked"] = (
            source_any,
            sum(1 for r in rows if _in_window(_epoch(r["created_at"]), start, end)),
        )
        res["scripts_done"] = (
            source_any,
            sum(
                1
                for r in rows
                if _script_non_empty(decode_json(r["script"]))
                and _in_window(_epoch(r["updated_at"]), start, end)
            ),
        )
        n_issues = 0
        for r in rows:
            rv = decode_json(r["review"])
            if not isinstance(rv, dict):
                continue
            if not _in_window(_epoch(rv.get("reviewed_at")), start, end):
                continue
            if rv.get("passed") is False or _issues_non_empty(rv.get("issues")):
                n_issues += 1
        res["issues_caught"] = (source_any, n_issues)
    else:
        res["topics_picked"] = (False, 0)
        res["scripts_done"] = (False, 0)
        res["issues_caught"] = (False, 0)

    # clips_rendered
    if table_exists(conn, "assets"):
        rows = conn.execute("SELECT type, created_at FROM assets").fetchall()
        res["clips_rendered"] = (
            len(rows) > 0,
            sum(
                1
                for r in rows
                if str(r["type"] or "").lower() == "video"
                and _in_window(_epoch(r["created_at"]), start, end)
            ),
        )
    else:
        res["clips_rendered"] = (False, 0)

    # distributions_done
    if table_exists(conn, "distribution"):
        rows = conn.execute("SELECT published_at FROM distribution").fetchall()
        res["distributions_done"] = (
            len(rows) > 0,
            sum(1 for r in rows if _in_window(_epoch(r["published_at"]), start, end)),
        )
    else:
        res["distributions_done"] = (False, 0)

    # replies_sent
    if table_exists(conn, "comment_messages"):
        rows = conn.execute("SELECT direction, sent_at FROM comment_messages").fetchall()
        res["replies_sent"] = (
            len(rows) > 0,
            sum(
                1
                for r in rows
                if r["direction"] == "out" and _in_window(_epoch(r["sent_at"]), start, end)
            ),
        )
    else:
        res["replies_sent"] = (False, 0)

    # leads_found（reply_log 由 M6 建；缺表 → no_data）
    if table_exists(conn, "reply_log"):
        rows = conn.execute("SELECT action, detail, created_at FROM reply_log").fetchall()
        n = 0
        for r in rows:
            if r["action"] != "record":
                continue
            detail = _payload_dict(r["detail"])
            if detail.get("outcome") != "escalated":
                continue
            if _in_window(_epoch(r["created_at"]), start, end):
                n += 1
        res["leads_found"] = (len(rows) > 0, n)
    else:
        res["leads_found"] = (False, 0)

    # metrics_collected
    if table_exists(conn, "metrics_snapshots"):
        rows = conn.execute("SELECT fetched_at, payload FROM metrics_snapshots").fetchall()
        res["metrics_collected"] = (
            len(rows) > 0,
            sum(
                1
                for r in rows
                if _in_window(_epoch(r["fetched_at"]), start, end)
                and _payload_dict(r["payload"]).get("status") == "ok"
            ),
        )
    else:
        res["metrics_collected"] = (False, 0)

    # lessons_distilled
    if table_exists(conn, "content_notes"):
        rows = conn.execute("SELECT kind, created_at FROM content_notes").fetchall()
        res["lessons_distilled"] = (
            len(rows) > 0,
            sum(
                1
                for r in rows
                if r["kind"] == "lesson" and _in_window(_epoch(r["created_at"]), start, end)
            ),
        )
    else:
        res["lessons_distilled"] = (False, 0)

    return res


def _window_snapshots(conn, start, end):
    """窗口内快照 → (ok_count, error_count, valid_rows)。

    valid_rows: [{'item_id','platform','epoch','id','metrics'}]（仅合法 ok 快照）。
    """
    if not table_exists(conn, "metrics_snapshots"):
        return 0, 0, []
    rows = conn.execute(
        "SELECT id, content_item_id, platform, fetched_at, payload FROM metrics_snapshots"
    ).fetchall()
    ok = error = 0
    valid = []
    for r in rows:
        ep = _epoch(r["fetched_at"])
        if not _in_window(ep, start, end):
            continue
        payload = _payload_dict(r["payload"])
        if payload.get("status") == "ok":
            ok += 1
        else:
            error += 1
        m = _snapshot_metrics(payload)
        if m is not None:
            valid.append(
                {
                    "item_id": r["content_item_id"],
                    "platform": r["platform"],
                    "epoch": ep,
                    "id": r["id"],
                    "metrics": m,
                }
            )
    return ok, error, valid


def _latest_per_item_platform(valid_rows) -> dict:
    """按 (item_id, platform) 取 fetched_at 最新一条（并列取后遍历到的）。"""
    latest = {}
    for row in sorted(valid_rows, key=lambda x: (x["epoch"], x["id"])):
        latest[(row["item_id"], row["platform"])] = row
    return latest


def weekly_review(anchor=None, now=None) -> dict:
    """自然周（Asia/Shanghai）复盘读面。只读；缺表不抛错。"""
    now_dt = _parse_now(now)
    w = week_window(anchor, now=now_dt)
    start_ep = _epoch(w["window"]["start"])
    end_ep = _epoch(w["window"]["end"])
    week_start_date = date.fromisoformat(w["week_start"])
    now_ep = now_dt.timestamp()

    conn = database.get_connection()
    try:
        # ── output：九槽周合计 ──
        slot_counts = _slot_counts(conn, start_ep, end_ep)
        slots = []
        n_ok = 0
        for key, label, role, unit in KPI_SLOTS:
            source_any, value = slot_counts.get(key, (False, 0))
            if not source_any:
                slot = {"key": key, "label": label, "role": role, "unit": unit,
                        "value": None, "status": "no_data", "display": "无数据"}
            else:
                slot = {"key": key, "label": label, "role": role, "unit": unit,
                        "value": value, "status": "ok", "display": str(value)}
                n_ok += 1
            slots.append(slot)
        output = {
            "slots": slots,
            "counts": {"slots_total": len(slots), "ok": n_ok, "no_data": len(slots) - n_ok},
        }

        # ── effect：快照 + 平台中位数 + 28 天回看基线 ──
        ok_win, err_win, valid_win = _window_snapshots(conn, start_ep, end_ep)
        latest_win = _latest_per_item_platform(valid_win)

        _, _, valid_back = _window_snapshots(
            conn, start_ep - BASE_DAYS * 86400, start_ep
        )
        latest_back = _latest_per_item_platform(valid_back)

        platforms = {}
        for platform in sorted({row["platform"] for row in latest_win.values()}):
            rows = [r for r in latest_win.values() if r["platform"] == platform]
            rates = [rt for rt in (_engagement_rate(r["metrics"]) for r in rows) if rt is not None]
            median = round(statistics.median(rates), RATE_ROUND) if rates else None

            back_rows = [r for r in latest_back.values() if r["platform"] == platform]
            back_rates = [
                rt for rt in (_engagement_rate(r["metrics"]) for r in back_rows)
                if rt is not None
            ]
            baseline_median = (
                round(statistics.median(back_rates), RATE_ROUND) if back_rates else None
            )
            back_epochs = [
                r["epoch"]
                for r in valid_back
                if r["platform"] == platform
            ]
            if back_epochs:
                earliest_date = datetime.fromtimestamp(min(back_epochs), tz=CST).date()
                days = min(BASE_DAYS, max(0, (week_start_date - earliest_date).days))
            else:
                days = 0
            state = evaluate_metric(
                "engagement_rate", median,
                baseline_median=baseline_median, baseline_days=days,
            )["state"]
            platforms[platform] = {
                "items": len(rows),
                "engagement_rate_median": median,
                "baseline": {"median": baseline_median, "days": days},
                "state": state,
            }
        effect = {"snapshots": {"ok": ok_win, "error": err_win}, "platforms": platforms}

        # ── quality：证据完整率 / 审片通过率 / 快照成功率 ──
        evidence_coverage = None
        review_pass_rate = None
        published_ids = set()
        if table_exists(conn, "content_items"):
            rows = conn.execute(
                "SELECT id, status, source_evidence, review FROM content_items"
            ).fetchall()
            if rows:
                n_ev = sum(1 for r in rows if _evidence_non_empty(decode_json(r["source_evidence"])))
                evidence_coverage = round(n_ev / len(rows), RATE_ROUND)
                reviews = [rv for rv in (decode_json(r["review"]) for r in rows)
                           if isinstance(rv, dict)]
                if reviews:
                    n_pass = sum(1 for rv in reviews if rv.get("passed") is True)
                    review_pass_rate = round(n_pass / len(reviews), RATE_ROUND)
            published_ids = {
                r["id"] for r in rows if r["status"] in PUBLISHED_STATUSES
            }
        total_snap = ok_win + err_win
        snapshot_ok_rate = round(ok_win / total_snap, RATE_ROUND) if total_snap else None
        quality = {
            "evidence_coverage": evidence_coverage,
            "review_pass_rate": review_pass_rate,
            "snapshot_ok_rate": snapshot_ok_rate,
        }

        # ── loop：快照覆盖率 / 有效复盘结论 ──
        snapshot_coverage = None
        lessons_active = None
        ok_items = set()
        if table_exists(conn, "metrics_snapshots"):
            for r in conn.execute(
                "SELECT content_item_id, payload FROM metrics_snapshots"
            ).fetchall():
                if _snapshot_metrics(_payload_dict(r["payload"])) is not None:
                    ok_items.add(r["content_item_id"])
        if published_ids:
            covered = sum(1 for i in published_ids if i in ok_items)
            snapshot_coverage = round(covered / len(published_ids), RATE_ROUND)

        if table_exists(conn, "content_notes"):
            rows = conn.execute(
                "SELECT note, expires_at FROM content_notes WHERE kind = 'lesson'"
            ).fetchall()
            if rows:
                n_active = 0
                for r in rows:
                    note = decode_json(r["note"])
                    exp = note.get("expires_at") if isinstance(note, dict) else None
                    if exp is None:
                        exp = r["expires_at"]
                    if exp is None or str(exp).strip() == "":
                        n_active += 1
                        continue
                    ep = _epoch(exp)
                    if ep is None or ep > now_ep:
                        n_active += 1
                lessons_active = n_active
        loop = {"snapshot_coverage": snapshot_coverage, "lessons_active": lessons_active}

        # ── evaluations（顺序固定）──
        evaluations = []
        for name in sorted(platforms):
            p = platforms[name]
            ev = evaluate_metric(
                "engagement_rate", p["engagement_rate_median"],
                baseline_median=p["baseline"]["median"],
                baseline_days=p["baseline"]["days"],
            )
            ev["scope"] = f"platform:{name}"
            evaluations.append(ev)
        for key in ("evidence_coverage", "review_pass_rate", "snapshot_ok_rate",
                    "snapshot_coverage", "lessons_active"):
            value = quality[key] if key in quality else loop[key]
            ev = evaluate_metric(key, value)
            ev["scope"] = "week"
            evaluations.append(ev)
    finally:
        conn.close()

    return {
        "version": METRICS_VERSION,
        "anchor": w["anchor"],
        "week_start": w["week_start"],
        "week_end": w["week_end"],
        "window": w["window"],
        "output": output,
        "effect": effect,
        "quality": quality,
        "loop": loop,
        "evaluations": evaluations,
    }

# ── 指标体检（add-video-metrics-scorecard）──────────────────────────────────
# 24 项指标按四层汇总成一张 scorecard：产出/质量/闭环取值 + 效果层按平台
# 中位数与 28 天基线带判定；只读、确定性、不触网。评估口径全部复用
# evaluate_metric / weekly_review，不新增第二套阈值。

SCORECARD_VERSION = 1
WEEK_EVALUATED_KEYS = (
    "evidence_coverage", "review_pass_rate", "snapshot_ok_rate",
    "snapshot_coverage", "lessons_active",
)
EFFECT_KEYS = tuple(METRIC_KEYS) + tuple(DERIVED_KEYS)


def _scorecard_display(value, unit) -> str:
    if value is None:
        return "—"
    if unit == "ratio":
        return f"{round(float(value) * 100, 1)}%"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value)


def _scorecard_median(values):
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return statistics.median(vals)


def _scorecard_value(value, unit):
    if value is None:
        return None
    if unit == "ratio":
        return round(float(value), RATE_ROUND)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _scorecard_effect_state(states) -> str:
    present = [s for s in states if s and s != "no_value"]
    if not present:
        return "no_value"
    for wanted in ("alert", "below_baseline", "above_baseline", "healthy", "no_baseline"):
        if wanted in present:
            return wanted
    return "no_value"


def _scorecard_row(d, value, state, **extra) -> dict:
    row = {
        "key": d["key"],
        "name": d["name"],
        "layer": d["layer"],
        "unit": d["unit"],
        "grain": d["grain"],
        "window": d["window"],
        "sources": list(d["sources"]),
        "owner": d["owner"],
        "polarity": d["polarity"],
        "threshold_policy": d["threshold_policy"],
        "definition": d["definition"],
        "value": value,
        "display": _scorecard_display(value, d["unit"]),
        "state": state,
    }
    if "floor" in d:
        row["floor"] = d["floor"]
    row.update(extra)
    return row


def build_scorecard(anchor=None, now=None) -> dict:
    """四层 24 指标体检读面：当前值 + 状态 + 效果层平台基线 + 需关注项。只读。"""
    weekly = weekly_review(anchor=anchor, now=now)
    start_ep = _epoch(weekly["window"]["start"])
    end_ep = _epoch(weekly["window"]["end"])
    week_start_date = date.fromisoformat(weekly["week_start"])

    conn = database.get_connection()
    try:
        _, _, valid_win = _window_snapshots(conn, start_ep, end_ep)
        _, _, valid_back = _window_snapshots(conn, start_ep - BASE_DAYS * 86400, start_ep)
    finally:
        conn.close()

    latest_win = _latest_per_item_platform(valid_win)
    latest_back = _latest_per_item_platform(valid_back)

    cur_vals = {}
    for row in latest_win.values():
        cur_vals.setdefault(row["platform"], []).append(derive_effect_metrics(row["metrics"]))
    back_vals = {}
    for row in latest_back.values():
        back_vals.setdefault(row["platform"], []).append(derive_effect_metrics(row["metrics"]))
    platforms = sorted(cur_vals)

    effect_platforms = {}
    for platform in platforms:
        rows = cur_vals.get(platform, [])
        backs = back_vals.get(platform, [])
        back_epochs = [r["epoch"] for r in valid_back if r["platform"] == platform]
        if back_epochs:
            earliest_date = datetime.fromtimestamp(min(back_epochs), tz=CST).date()
            days = min(BASE_DAYS, max(0, (week_start_date - earliest_date).days))
        else:
            days = 0
        per_key = {}
        for key in EFFECT_KEYS:
            unit = _METRIC_INDEX[key]["unit"]
            value = _scorecard_value(_scorecard_median(d.get(key) for d in rows), unit)
            baseline_median = _scorecard_value(
                _scorecard_median(d.get(key) for d in backs), unit
            )
            ev = evaluate_metric(
                key, value, baseline_median=baseline_median, baseline_days=days
            )
            per_key[key] = {
                "value": value,
                "display": _scorecard_display(value, unit),
                "state": ev["state"],
                "baseline_median": baseline_median,
                "baseline_days": days,
                "band": ev["band"],
                "items": len(rows),
            }
        effect_platforms[platform] = per_key

    week_evals = {e["metric"]: e for e in weekly["evaluations"] if e.get("scope") == "week"}
    slot_by_key = {s["key"]: s for s in weekly["output"]["slots"]}
    quality = weekly["quality"]
    loop = weekly["loop"]

    rows_by_layer = {key: [] for key, _ in LAYERS}
    rows = []
    for d in METRIC_DEFS:
        key, layer = d["key"], d["layer"]
        if layer == "output":
            value = slot_by_key.get(key, {}).get("value")
            state = "no_policy" if value is not None else "no_value"
            row = _scorecard_row(d, value, state)
        elif layer in ("quality", "loop"):
            value = (quality if layer == "quality" else loop).get(key)
            state = week_evals.get(key, {}).get("state") or evaluate_metric(key, value)["state"]
            row = _scorecard_row(d, value, state)
        else:
            flat_cur = [m.get(key) for plist in cur_vals.values() for m in plist]
            value = _scorecard_value(_scorecard_median(flat_cur), d["unit"])
            per_platform = {}
            for platform in platforms:
                entry = effect_platforms[platform][key]
                per_platform[platform] = {
                    "value": entry["value"],
                    "display": entry["display"],
                    "state": entry["state"],
                    "baseline_median": entry["baseline_median"],
                    "baseline_days": entry["baseline_days"],
                    "band": entry["band"],
                    "items": entry["items"],
                }
            state = _scorecard_effect_state(
                [per_platform[p]["state"] for p in per_platform]
            )
            row = _scorecard_row(d, value, state, platforms=per_platform)
        rows.append(row)
        rows_by_layer[layer].append(row)

    evaluations = []
    for platform in platforms:
        for key in EFFECT_KEYS:
            entry = effect_platforms[platform][key]
            ev = evaluate_metric(
                key, entry["value"], baseline_median=entry["baseline_median"],
                baseline_days=entry["baseline_days"],
            )
            ev["scope"] = f"platform:{platform}"
            ev["metric_name"] = _METRIC_INDEX[key]["name"]
            ev["layer"] = _METRIC_INDEX[key]["layer"]
            evaluations.append(ev)
    for key in WEEK_EVALUATED_KEYS:
        value = quality[key] if key in quality else loop[key]
        ev = evaluate_metric(key, value)
        ev["scope"] = "week"
        ev["metric_name"] = _METRIC_INDEX[key]["name"]
        ev["layer"] = _METRIC_INDEX[key]["layer"]
        evaluations.append(ev)

    attention = [
        {
            **ev,
            "display": _scorecard_display(ev["value"], _METRIC_INDEX[ev["metric"]]["unit"]),
        }
        for ev in evaluations
        if ev["state"] == "alert"
    ]

    by_state = {}
    for row in rows:
        by_state[row["state"]] = by_state.get(row["state"], 0) + 1

    return {
        "version": SCORECARD_VERSION,
        "anchor": weekly["anchor"],
        "week_start": weekly["week_start"],
        "week_end": weekly["week_end"],
        "window": weekly["window"],
        "counts": {
            "total": len(rows),
            "by_layer": {key: len(rows_by_layer[key]) for key, _ in LAYERS},
            "by_state": dict(sorted(by_state.items())),
            "alerts": len(attention),
        },
        "layers": [
            {"key": key, "name": name, "metrics": rows_by_layer[key]}
            for key, name in LAYERS
        ],
        "evaluations": evaluations,
        "attention": attention,
    }


# ── 多周指标趋势（add-video-metrics-trend）──────────────────────────────────
# 以 anchor 所在自然周为终点，按时间升序回看 N 周：每周复用 weekly_review +
# build_scorecard，输出产出/质量/效果/闭环摘要、效果层平台中位数与状态、
# 告警明细与告警数变化。只读、确定性、不新增阈值。

TREND_VERSION = 1
TREND_DEFAULT_WEEKS = 4
TREND_MAX_WEEKS = 12


def _trend_validate_weeks(weeks) -> int:
    if isinstance(weeks, bool) or not isinstance(weeks, int):
        raise ValueError("invalid_weeks")
    if weeks < 1 or weeks > TREND_MAX_WEEKS:
        raise ValueError("invalid_weeks")
    return weeks


def _trend_series(entries, all_platforms) -> dict:
    """把每周 entry 折成图表 / 平台对比用的序列（时间升序，确定）。"""
    weeks = [
        {
            "week_start": e["week_start"],
            "week_end": e["week_end"],
            "is_anchor_week": e["is_anchor_week"],
            "alerts_count": e["alerts_count"],
        }
        for e in entries
    ]
    platforms = []
    for name in sorted(all_platforms):
        scope = f"platform:{name}"
        points = []
        values = []
        alert_weeks = 0
        alerts_total = 0
        for e in entries:
            p = e["platforms"].get(name)
            platform_alerts = sum(1 for a in e["alerts"] if a.get("scope") == scope)
            alerts_total += platform_alerts
            if platform_alerts > 0:
                alert_weeks += 1
            if p is None:
                points.append({
                    "week_start": e["week_start"],
                    "week_end": e["week_end"],
                    "engagement_rate_median": None,
                    "baseline_median": None,
                    "baseline_days": 0,
                    "state": "no_value",
                    "alerts_count": platform_alerts,
                })
                continue
            value = p["engagement_rate_median"]
            points.append({
                "week_start": e["week_start"],
                "week_end": e["week_end"],
                "engagement_rate_median": value,
                "baseline_median": p["baseline_median"],
                "baseline_days": p["baseline_days"],
                "state": p["state"],
                "alerts_count": platform_alerts,
            })
            if value is not None:
                values.append({"week_start": e["week_start"], "value": value})
        latest_point = points[-1] if points else None
        previous_point = points[-2] if len(points) > 1 else None
        latest_val = latest_point["engagement_rate_median"] if latest_point else None
        previous_val = previous_point["engagement_rate_median"] if previous_point else None
        delta = (
            round(latest_val - previous_val, RATE_ROUND)
            if latest_val is not None and previous_val is not None
            else None
        )
        best = worst = None
        for item in values:
            if best is None or item["value"] > best["value"]:
                best = item
            if worst is None or item["value"] < worst["value"]:
                worst = item
        platforms.append({
            "platform": name,
            "points": points,
            "latest": latest_val,
            "previous": previous_val,
            "delta": delta,
            "baseline_median": latest_point["baseline_median"] if latest_point else None,
            "baseline_days": latest_point["baseline_days"] if latest_point else 0,
            "state": latest_point["state"] if latest_point else "no_value",
            "alert_weeks": alert_weeks,
            "alerts_total": alerts_total,
            "best": dict(best) if best else None,
            "worst": dict(worst) if worst else None,
        })
    return {"weeks": weeks, "platforms": platforms}


def build_trend(weeks=TREND_DEFAULT_WEEKS, anchor=None, now=None) -> dict:
    """多周指标趋势读面：时间升序返回每周四层摘要、效果层平台状态与告警。只读。"""
    weeks = _trend_validate_weeks(weeks)
    now_dt = _parse_now(now)
    w = week_window(anchor, now=now_dt)
    anchor_week_start = date.fromisoformat(w["week_start"])
    anchor_ws = w["week_start"]

    entries = []
    all_platforms = set()
    for offset in range(weeks - 1, -1, -1):
        week_start = anchor_week_start - timedelta(days=7 * offset)
        ws = week_start.isoformat()
        weekly = weekly_review(anchor=ws, now=now_dt)
        score = build_scorecard(anchor=ws, now=now_dt)

        effect_layer = next(l for l in score["layers"] if l["key"] == "effect")
        effect_rows = {m["key"]: m for m in effect_layer["metrics"]}
        views_by_platform = effect_rows["views"].get("platforms") or {}

        platforms = {}
        for name in sorted(weekly["effect"]["platforms"]):
            pw = weekly["effect"]["platforms"][name]
            pv = views_by_platform.get(name) or {}
            platforms[name] = {
                "items": pw["items"],
                "engagement_rate_median": pw["engagement_rate_median"],
                "baseline_median": pw["baseline"]["median"],
                "baseline_days": pw["baseline"]["days"],
                "state": pw["state"],
                "views_median": pv.get("value"),
                "views_state": pv.get("state"),
            }
            all_platforms.add(name)

        out_counts = weekly["output"]["counts"]
        entries.append({
            "week_start": weekly["week_start"],
            "week_end": weekly["week_end"],
            "is_anchor_week": ws == anchor_ws,
            "output": {
                "slots_ok": out_counts["ok"],
                "slots_total": out_counts["slots_total"],
                "slots": {s["key"]: s["value"] for s in weekly["output"]["slots"]},
            },
            "snapshots": dict(weekly["effect"]["snapshots"]),
            "platforms": platforms,
            "quality": dict(weekly["quality"]),
            "loop": dict(weekly["loop"]),
            "by_state": dict(score["counts"]["by_state"]),
            "alerts_count": score["counts"]["alerts"],
            "alerts": [
                {
                    "metric": ev["metric"],
                    "metric_name": ev["metric_name"],
                    "scope": ev["scope"],
                    "display": ev["display"],
                    "value": ev["value"],
                    "band": ev["band"],
                    "baseline_median": ev["baseline_median"],
                    "baseline_days": ev["baseline_days"],
                }
                for ev in score["attention"]
            ],
        })

    latest_alerts = entries[-1]["alerts_count"]
    previous_alerts = entries[-2]["alerts_count"] if len(entries) > 1 else None
    alerts_delta = (
        latest_alerts - previous_alerts if previous_alerts is not None else None
    )
    return {
        "version": TREND_VERSION,
        "anchor": w["anchor"],
        "weeks_requested": weeks,
        "weeks": entries,
        "platforms": sorted(all_platforms),
        "series": _trend_series(entries, all_platforms),
        "counts": {
            "weeks": len(entries),
            "weeks_with_alerts": sum(1 for e in entries if e["alerts_count"] > 0),
            "alerts_total": sum(e["alerts_count"] for e in entries),
            "latest_alerts": latest_alerts,
            "previous_alerts": previous_alerts,
            "alerts_delta": alerts_delta,
        },
    }
