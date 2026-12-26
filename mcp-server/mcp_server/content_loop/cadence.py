"""content_loop.cadence（M10 add-video-fleet-cadence）：舰队日节奏面的只读契约复核与 9 槽日 board。

只读：不写任何表、不开新表、不改 schema；不联网、不读任何平台登录态。
时间一律按 Asia/Shanghai（UTC+8 固定偏移，无夏令时）切自然日，窗口半开 [start, end)。
"""

import copy
import json
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone

from ..db import database
from . import ontology
from .store import decode_json, table_exists

CADENCE_VERSION = 1
FLEET_REF = "video-studio-fleet"
ROLES_REF = "video-studio-roles"
FLEET_PACK_ID = "C6OQ8iJdICGH9dC9uBv0EQ"
ROLES_PACK_ID = "RrFgtQunCVzOemf4np5AWQ"
GATE_ROLES = ("video-reviewer",)
MIN_CRON_GAP_MINUTES = 30
DAY_TZ_OFFSET_HOURS = 8

CST = timezone(timedelta(hours=DAY_TZ_OFFSET_HOURS))

# 7 个岗位（顺序即交接顺序）：上架冻结的 video-studio-roles v1 镜像。
MEMBERS = (
    {"ref": "analyst", "preset": "video-analyst", "title": "归因位",
     "cron": "0 7 * * *", "roles_pack": ROLES_REF},
    {"ref": "scout", "preset": "video-scout", "title": "选题位",
     "cron": "30 8 * * *", "roles_pack": ROLES_REF},
    {"ref": "writer", "preset": "video-writer", "title": "编导位",
     "cron": "15 9 * * *", "roles_pack": ROLES_REF},
    {"ref": "producer", "preset": "video-producer", "title": "制作位",
     "cron": "0 10 * * *", "roles_pack": ROLES_REF},
    {"ref": "reviewer", "preset": "video-reviewer", "title": "闸位",
     "cron": "45 10 * * *", "roles_pack": ROLES_REF},
    {"ref": "publisher", "preset": "video-publisher", "title": "分发位",
     "cron": "30 11 * * *", "roles_pack": ROLES_REF},
    {"ref": "engager", "preset": "video-engager", "title": "互动位",
     "cron": "0 13,19 * * *", "roles_pack": ROLES_REF},
)

# 6 条 handoff 边（与 fleet.orchestration.edges 中 kind=handoff 一致）。
HANDOFF_EDGES = (
    {"from": "analyst", "to": "scout"},
    {"from": "scout", "to": "writer"},
    {"from": "writer", "to": "producer"},
    {"from": "producer", "to": "reviewer"},
    {"from": "reviewer", "to": "publisher"},
    {"from": "publisher", "to": "engager"},
)

# 9 个 KPI slot（顺序固定）；role 是负责该槽的 member ref。
KPI_SLOTS = (
    {"key": "topics_picked", "label": "立项选题", "role": "scout", "unit": "个"},
    {"key": "scripts_done", "label": "脚本包", "role": "writer", "unit": "份"},
    {"key": "clips_rendered", "label": "成片", "role": "producer", "unit": "支"},
    {"key": "issues_caught", "label": "拦截", "role": "reviewer", "unit": "处"},
    {"key": "distributions_done", "label": "分发", "role": "publisher", "unit": "次"},
    {"key": "replies_sent", "label": "回复", "role": "engager", "unit": "条"},
    {"key": "leads_found", "label": "线索", "role": "engager", "unit": "条"},
    {"key": "metrics_collected", "label": "数据快照", "role": "analyst", "unit": "条"},
    {"key": "lessons_distilled", "label": "复盘结论", "role": "analyst", "unit": "条"},
)

_DEFAULT_CONTRACT = {
    "members": MEMBERS,
    "handoff_edges": HANDOFF_EDGES,
    "gate_roles": list(GATE_ROLES),
    "kpi_slots": KPI_SLOTS,
    "pack_ids": {"fleet": FLEET_PACK_ID, "roles": ROLES_PACK_ID},
}

_MEMBER_REFS = tuple(m["ref"] for m in MEMBERS)
_KPI_KEYS = tuple(s["key"] for s in KPI_SLOTS)
_EDGE_PAIRS = {(e["from"], e["to"]) for e in HANDOFF_EDGES}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MINUTE_RE = re.compile(r"^\d{1,2}$")
_HOURS_RE = re.compile(r"^\d{1,2}(,\d{1,2})*$")


def cron_times(member_or_cron) -> list[int]:
    """5 段式 cron `M H[,H...] * * *` → 当天时刻分钟数升序列表（hour*60+minute）。不合规 → invalid_cron。"""
    if isinstance(member_or_cron, Mapping):
        cron = member_or_cron.get("cron")
    else:
        cron = member_or_cron
    if not isinstance(cron, str):
        raise ValueError("invalid_cron")
    parts = cron.split()
    if len(parts) != 5:
        raise ValueError("invalid_cron")
    minute_s, hours_s, dom, month, dow = parts
    if dom != "*" or month != "*" or dow != "*":
        raise ValueError("invalid_cron")
    if not _MINUTE_RE.match(minute_s) or not _HOURS_RE.match(hours_s):
        raise ValueError("invalid_cron")
    minute = int(minute_s)
    if not 0 <= minute <= 59:
        raise ValueError("invalid_cron")
    times = []
    for h in hours_s.split(","):
        hour = int(h)
        if not 0 <= hour <= 23:
            raise ValueError("invalid_cron")
        times.append(hour * 60 + minute)
    return sorted(times)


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


def normalize_day(day=None, now=None) -> str:
    """把 day（YYYY-MM-DD）或 now 归一化为 Asia/Shanghai 自然日字符串。"""
    now_dt = _parse_now(now)
    if day is None:
        return now_dt.astimezone(CST).date().isoformat()
    if not isinstance(day, str) or not _DATE_RE.match(day):
        raise ValueError("invalid_day")
    try:
        date.fromisoformat(day)
    except ValueError:
        raise ValueError("invalid_day")
    return day


def _day_window(day_str: str) -> tuple[datetime, datetime]:
    d = date.fromisoformat(day_str)
    start = datetime(d.year, d.month, d.day, tzinfo=CST)
    return start, start + timedelta(days=1)


def _window_dict(day_str: str) -> dict:
    start, end = _day_window(day_str)
    return {
        "start": start.astimezone(timezone.utc).isoformat(),
        "end": end.astimezone(timezone.utc).isoformat(),
    }


def _epoch(ts):
    """时间串 → epoch 秒；naive 视为 UTC；None / 空串 / 不可解析 → None。"""
    if ts is None:
        return None
    s = str(ts).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _normalize_edge(raw):
    if isinstance(raw, Mapping):
        a, b = raw.get("from"), raw.get("to")
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        a, b = raw[0], raw[1]
    else:
        return None
    if not isinstance(a, str) or not isinstance(b, str) or not a or not b:
        return None
    return {"from": a, "to": b}


def validate_cadence_contract(contract=None) -> dict:
    """复核舰队契约：7 岗 / 9 KPI slot / 唯一闸位 / 单链 handoff / cron 错峰 ≥30min / packId 冻结值。"""
    if contract is None:
        c = copy.deepcopy(_DEFAULT_CONTRACT)
    elif isinstance(contract, Mapping):
        c = {
            "members": copy.deepcopy(contract.get("members", list(MEMBERS))),
            "handoff_edges": copy.deepcopy(contract.get("handoff_edges", list(HANDOFF_EDGES))),
            "gate_roles": copy.deepcopy(contract.get("gate_roles", list(GATE_ROLES))),
            "kpi_slots": copy.deepcopy(contract.get("kpi_slots", list(KPI_SLOTS))),
            "pack_ids": copy.deepcopy(
                contract.get("pack_ids", {"fleet": FLEET_PACK_ID, "roles": ROLES_PACK_ID})
            ),
        }
    else:
        c = copy.deepcopy(_DEFAULT_CONTRACT)
        c["_contract_bad"] = True

    errors: list[str] = []
    if c.get("_contract_bad"):
        errors.append("contract: 必须是 dict 或 None")

    # 1) members
    raw_members = c.get("members")
    members_out: list[dict] = []
    member_refs: list[str] = []
    if not isinstance(raw_members, (list, tuple)):
        errors.append("members: 必须是列表")
        raw_members = []
    if len(raw_members) != 7:
        errors.append(f"members: 需要 7 个岗位，实际 {len(raw_members)} 个")
    for m in raw_members:
        if not isinstance(m, Mapping):
            errors.append("members: 存在非 dict 成员")
            continue
        ref = m.get("ref")
        if not isinstance(ref, str) or not ref:
            errors.append("members: 成员缺少 ref")
            continue
        if ref in member_refs:
            errors.append(f"members: ref 重复 {ref}")
        member_refs.append(ref)
        preset = m.get("preset")
        title = m.get("title")
        cron = m.get("cron")
        if not isinstance(preset, str) or not preset.startswith("video-"):
            errors.append(f"members: {ref} 的 preset 必须以 video- 开头（实际 {preset!r}）")
        if m.get("roles_pack") != ROLES_REF:
            errors.append(f"members: {ref} 的 roles_pack 必须指向 {ROLES_REF}（实际 {m.get('roles_pack')!r}）")
        times: list[int] = []
        try:
            times = cron_times(cron)
        except ValueError:
            errors.append(f"members: {ref} 的 cron 无法解析（{cron!r}）")
        members_out.append({
            "ref": ref, "preset": preset, "title": title, "cron": cron, "times": times,
        })
    missing_refs = [r for r in _MEMBER_REFS if r not in member_refs]
    extra_refs = [r for r in member_refs if r not in _MEMBER_REFS]
    if missing_refs:
        errors.append(f"members: 缺少 ref {missing_refs}")
    if extra_refs:
        errors.append(f"members: 未知 ref {extra_refs}")

    # 2) kpi_slots
    raw_slots = c.get("kpi_slots")
    kpi_out: list[dict] = []
    if not isinstance(raw_slots, (list, tuple)):
        errors.append("kpi_slots: 必须是列表")
        raw_slots = []
    seen_keys: list[str] = []
    for s in raw_slots:
        if not isinstance(s, Mapping):
            errors.append("kpi_slots: 存在非 dict slot")
            continue
        key = s.get("key")
        if not isinstance(key, str) or not key:
            errors.append("kpi_slots: slot 缺少 key")
            continue
        if key in seen_keys:
            errors.append(f"kpi_slots: key 重复 {key}")
        seen_keys.append(key)
        role = s.get("role")
        if role not in member_refs:
            errors.append(f"kpi_slots: {key} 的 role {role!r} 不是存在的 member ref")
        kpi_out.append({
            "key": key, "label": s.get("label"), "role": role, "unit": s.get("unit"),
        })
    missing_keys = [k for k in _KPI_KEYS if k not in seen_keys]
    extra_keys = [k for k in seen_keys if k not in _KPI_KEYS]
    if missing_keys:
        errors.append(f"kpi_slots: 缺少 key {missing_keys}")
    if extra_keys:
        errors.append(f"kpi_slots: 未知 key {extra_keys}")

    # 3) gate_roles
    gate_roles = c.get("gate_roles")
    if not isinstance(gate_roles, (list, tuple)) or list(gate_roles) != list(GATE_ROLES):
        errors.append(f"gate_roles: 必须只有 {list(GATE_ROLES)}（实际 {gate_roles!r}）")
        gate_out = list(gate_roles) if isinstance(gate_roles, (list, tuple)) else []
    else:
        gate_out = list(gate_roles)

    # 4) handoff_edges
    raw_edges = c.get("handoff_edges")
    edges_out: list[dict] = []
    if not isinstance(raw_edges, (list, tuple)):
        errors.append("handoff_edges: 必须是列表")
        raw_edges = []
    for raw in raw_edges:
        edge = _normalize_edge(raw)
        if edge is None:
            errors.append(f"handoff_edges: 边格式非法 {raw!r}")
            continue
        edges_out.append(edge)
    edge_set = {(e["from"], e["to"]) for e in edges_out}
    if edge_set != _EDGE_PAIRS:
        missing = sorted(_EDGE_PAIRS - edge_set)
        extra = sorted(edge_set - _EDGE_PAIRS)
        if missing:
            errors.append(f"handoff_edges: 缺少边 {missing}")
        if extra:
            errors.append(f"handoff_edges: 多余边 {extra}")
    indeg = {r: 0 for r in member_refs}
    outdeg = {r: 0 for r in member_refs}
    for e in edges_out:
        if e["from"] in outdeg:
            outdeg[e["from"]] += 1
        if e["to"] in indeg:
            indeg[e["to"]] += 1
    chain_ok = (
        len(member_refs) == 7
        and indeg.get("analyst") == 0 and outdeg.get("analyst") == 1
        and indeg.get("engager") == 1 and outdeg.get("engager") == 0
        and all(indeg.get(r) == 1 and outdeg.get(r) == 1
                for r in member_refs if r not in ("analyst", "engager"))
        and len(edges_out) == 6
    )
    if not chain_ok:
        errors.append("handoff_edges: 不是 analyst→…→engager 的单链（每个成员入度/出度 ≤1）")

    # 5) cron 错峰
    all_times: list[int] = []
    for m in members_out:
        all_times.extend(m["times"])
    unique_times = sorted(set(all_times))
    min_gap = None
    if len(unique_times) >= 2:
        min_gap = min(b - a for a, b in zip(unique_times, unique_times[1:]))
        if min_gap < MIN_CRON_GAP_MINUTES:
            errors.append(f"cron: 最小错峰间隔 {min_gap} 分钟 < {MIN_CRON_GAP_MINUTES} 分钟")

    # 7) pack ids
    pack_ids = c.get("pack_ids")
    if not isinstance(pack_ids, Mapping) or (
        pack_ids.get("fleet") != FLEET_PACK_ID or pack_ids.get("roles") != ROLES_PACK_ID
    ):
        errors.append(
            f"pack_ids: 与上架冻结值不一致（应 fleet={FLEET_PACK_ID} roles={ROLES_PACK_ID}，"
            f"实际 {dict(pack_ids) if isinstance(pack_ids, Mapping) else pack_ids!r}）"
        )
        pack_out = {
            "fleet": pack_ids.get("fleet") if isinstance(pack_ids, Mapping) else None,
            "roles": pack_ids.get("roles") if isinstance(pack_ids, Mapping) else None,
        }
    else:
        pack_out = {"fleet": pack_ids["fleet"], "roles": pack_ids["roles"]}

    return {
        "version": CADENCE_VERSION,
        "ok": not errors,
        "errors": errors,
        "fleet_ref": FLEET_REF,
        "roles_ref": ROLES_REF,
        "pack_ids": pack_out,
        "members": members_out,
        "handoff_edges": edges_out,
        "gate_roles": gate_out,
        "kpi_slots": kpi_out,
        "min_cron_gap_minutes": min_gap,
    }


# ── 9 槽日计数 ──────────────────────────────────────────────────────────────


def _in_window(t, start: float, end: float) -> bool:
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


def _slot_counts(conn, start: float, end: float) -> dict:
    """九槽 (source_any: bool, value: int)；缺表 → (False, 0)。"""
    res: dict[str, tuple[bool, int]] = {}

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

    if table_exists(conn, "distribution"):
        rows = conn.execute("SELECT published_at FROM distribution").fetchall()
        res["distributions_done"] = (
            len(rows) > 0,
            sum(1 for r in rows if _in_window(_epoch(r["published_at"]), start, end)),
        )
    else:
        res["distributions_done"] = (False, 0)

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

    if table_exists(conn, "metrics_snapshots"):
        rows = conn.execute(
            "SELECT fetched_at, platform, source, payload FROM metrics_snapshots"
        ).fetchall()
        trusted_rows = [
            r for r in rows if ontology.is_trusted_source(r["source"], r["platform"])
        ]
        res["metrics_collected"] = (
            len(trusted_rows) > 0,
            sum(
                1
                for r in trusted_rows
                if _in_window(_epoch(r["fetched_at"]), start, end)
                and _payload_dict(r["payload"]).get("status") == "ok"
            ),
        )
    else:
        res["metrics_collected"] = (False, 0)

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


def _member_views() -> list[dict]:
    return [
        {"ref": m["ref"], "preset": m["preset"], "title": m["title"], "cron": m["cron"],
         "times": cron_times(m)}
        for m in MEMBERS
    ]


def build_cadence_board(day=None, now=None) -> dict:
    """按 Asia/Shanghai 自然日读 9 个 KPI slot 的真实计数；源表为空 → no_data / 「无数据」。"""
    day_str = normalize_day(day, now)
    window = _window_dict(day_str)
    start, end = _day_window(day_str)
    start_ep, end_ep = start.timestamp(), end.timestamp()

    conn = database.get_connection()
    try:
        counts = _slot_counts(conn, start_ep, end_ep)
    finally:
        conn.close()

    slots = []
    n_ok = 0
    for spec in KPI_SLOTS:
        source_any, value = counts.get(spec["key"], (False, 0))
        if source_any:
            status, val, display = "ok", int(value), str(int(value))
            n_ok += 1
        else:
            status, val, display = "no_data", None, "无数据"
        slots.append({
            "key": spec["key"], "label": spec["label"], "role": spec["role"],
            "unit": spec["unit"], "value": val, "status": status, "display": display,
        })

    return {
        "version": CADENCE_VERSION,
        "day": day_str,
        "window": window,
        "members": _member_views(),
        "gate_roles": list(GATE_ROLES),
        "slots": slots,
        "counts": {"slots_total": len(KPI_SLOTS), "ok": n_ok, "no_data": len(KPI_SLOTS) - n_ok},
    }