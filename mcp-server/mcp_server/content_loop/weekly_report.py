"""周报：把周体检（scorecard）与多周趋势（trend）合成可存档、可定时产出的周报。

读取面：
- `build_weekly_report(anchor=None, weeks=4, now=None)`：纯只读、确定性；anchor 缺省为
  「上一完整自然周」（周日），把四层体检、多周告警变化、平台对比、亮点/风险/建议动作
  与 Markdown 周报一次算出。
- `list_weekly_reports(limit=10)`：已生成周报（新→旧）；缺表返回空列表。

写入面：
- `generate_weekly_report(anchor=None, weeks=4, trigger="cli", force=False, now=None)`：
  生成并写入 `weekly_reports`；同一 `week_start` 已有成功周报时默认幂等返回
  `{ok:true, not_due:true, reason:"already_generated", report:...}`，`force=True` 才追加新一期。
- CLI：`python -m mcp_server.content_loop.weekly_report [--anchor YYYY-MM-DD] [--weeks 4] [--force]`
  及脚本 `mcp-server/scripts/content_weekly_report.py`；输出 JSON，ok=true 退出码 0，否则 1。
  舰队日节奏可每日调用：每个完整自然周只落一期周报，下一周自动产出新一期。
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import timedelta, timezone
from pathlib import Path

from ..db import database
from . import metrics as metrics_core
from . import ontology
from .store import table_exists

WEEKLY_REPORT_VERSION = 1
REPORT_DEFAULT_LIMIT = 10
REPORT_MAX_LIMIT = 100

_STATE_CN = {
    "healthy": "健康",
    "alert": "需关注",
    "above_baseline": "高于基线",
    "below_baseline": "低于基线",
    "no_baseline": "缺基线",
    "no_policy": "仅记录",
    "no_value": "无数据",
}


def _fmt_rate(value) -> str:
    if value is None:
        return "—"
    return f"{round(float(value) * 100, 1):.1f}%"


def _fmt_num(value) -> str:
    if value is None:
        return "—"
    return str(int(value)) if float(value).is_integer() else str(value)


def _fmt_delta(value) -> str:
    if value is None:
        return "—"
    return f"{float(value) * 100:+.1f} pp"


def _state_cn(state) -> str:
    return _STATE_CN.get(state, state or "—")


def default_report_anchor(now=None) -> str:
    """上一完整自然周（Asia/Shanghai）的周日日期；周一跑出上周，周日跑出上周日结束的那周。"""
    now_dt = metrics_core._parse_now(now)
    today = now_dt.astimezone(metrics_core.CST).date()
    days_back = today.weekday() + 1  # 周一=1 … 周日=7
    return (today - timedelta(days=days_back)).isoformat()


def _verdict(counts) -> str:
    latest = counts["latest_alerts"]
    previous = counts["previous_alerts"]
    delta = counts["alerts_delta"]
    if latest == 0 and (previous in (0, None)):
        return "clean"
    if delta is None:
        return "stable"
    if delta < 0:
        return "converging"
    if delta > 0:
        return "expanding"
    return "stable"


def _platform_rows(trend) -> list[dict]:
    keys = (
        "platform", "latest", "previous", "delta", "baseline_median", "baseline_days",
        "state", "alert_weeks", "alerts_total", "best", "worst",
    )
    rows = []
    for p in trend["series"]["platforms"]:
        rows.append({k: p.get(k) for k in keys})
    return rows


def _platform_effect_line(p) -> str:
    if p["latest"] is None:
        return f"{p['platform']} 无快照"
    if p["baseline_median"] is None:
        base = "缺基线"
    else:
        base = f"基线 {_fmt_rate(p['baseline_median'])}（{p['baseline_days']} 天）"
    return f"{p['platform']} 互动 {_fmt_rate(p['latest'])}（{_state_cn(p['state'])}，{base}）"


def _build_insights(latest, platform_rows, counts, quality, loop) -> tuple[list, list, list]:
    highlights: list[str] = []
    risks: list[str] = []
    actions: list[str] = []

    alerts = latest["alerts"]
    if latest["alerts_count"] == 0:
        highlights.append("本周无指标告警")
    for p in platform_rows:
        if p["latest"] is not None and p["state"] in ("above_baseline", "healthy"):
            highlights.append(
                f"{p['platform']} 互动率 {_fmt_rate(p['latest'])}（{_state_cn(p['state'])}）"
            )
    slots_ok = latest["output"]["slots_ok"]
    slots_total = latest["output"]["slots_total"]
    if slots_ok:
        highlights.append(f"产出九槽有数据 {slots_ok}/{slots_total}")
    if quality.get("evidence_coverage") == 1.0:
        highlights.append("证据完整率 100.0%")
    if quality.get("snapshot_ok_rate") == 1.0:
        highlights.append("快照成功率 100.0%")
    if counts["alerts_delta"] is not None and counts["alerts_delta"] < 0:
        highlights.append(f"告警较上周减少 {abs(counts['alerts_delta'])} 条")

    for a in alerts:
        line = f"{a['metric_name']} · {a['scope']} · {a['display']}"
        if a.get("band"):
            line += f"（基线带 {a['band'][0]} ~ {a['band'][1]}）"
        risks.append(line)
    if slots_ok < slots_total:
        ready = latest["output"]["slots"]
        missing = [label for key, label, _role, _unit in metrics_core.KPI_SLOTS
                   if ready.get(key) is None]
        risks.append(f"产出槽无数据 {slots_total - slots_ok} 个（{'、'.join(missing)}）"
                     if missing else f"产出槽有数据 {slots_ok}/{slots_total}")
    if quality.get("evidence_coverage") is not None and quality["evidence_coverage"] < 1.0:
        risks.append(f"证据完整率 {_fmt_rate(quality['evidence_coverage'])}")
    if quality.get("review_pass_rate") is not None and quality["review_pass_rate"] < 1.0:
        risks.append(f"审片通过率 {_fmt_rate(quality['review_pass_rate'])}")
    if quality.get("snapshot_ok_rate") is not None and quality["snapshot_ok_rate"] < 1.0:
        risks.append(f"快照成功率 {_fmt_rate(quality['snapshot_ok_rate'])}")
    if loop.get("snapshot_coverage") is not None and loop["snapshot_coverage"] < 1.0:
        risks.append(f"快照覆盖率 {_fmt_rate(loop['snapshot_coverage'])}")
    snap_err = (latest.get("snapshots") or {}).get("error") or 0
    if snap_err:
        risks.append(f"本周快照抓取失败 {snap_err} 条")
    if loop.get("lessons_active") in (None, 0):
        risks.append("本周没有有效复盘结论")

    for p in platform_rows:
        scope = f"platform:{p['platform']}"
        n = sum(1 for a in alerts if a.get("scope") == scope)
        if n:
            actions.append(
                f"优先复盘 {p['platform']} 跌破基线的 {n} 条告警，检查选题/封面/发布时段并做小步实验"
            )
    if counts["alerts_delta"] is not None and counts["alerts_delta"] > 0:
        actions.append(f"告警较上周增加 {counts['alerts_delta']} 条，先收敛新增告警再扩量")
    if slots_ok < slots_total:
        missing = [label for key, label, _role, _unit in metrics_core.KPI_SLOTS
                   if latest["output"]["slots"].get(key) is None]
        actions.append(f"补齐本周无数据槽位：{'、'.join(missing)}" if missing else "补齐本周无数据槽位")
    if quality.get("evidence_coverage") is not None and quality["evidence_coverage"] < 1.0:
        actions.append("补齐内容证据链接，提升证据完整率")
    if quality.get("snapshot_ok_rate") is not None and quality["snapshot_ok_rate"] < 1.0:
        actions.append("排查失败快照并重跑 content_sync")
    if loop.get("lessons_active") in (None, 0):
        actions.append("本周没有有效复盘结论，跑 lessons_derive 沉淀 lessons")
    if not actions:
        actions.append("保持当前节奏，继续按日同步与周复盘")

    def _dedupe(items):
        seen = set()
        out = []
        for item in items:
            if item not in seen:
                seen.add(item)
                out.append(item)
        return out

    return _dedupe(highlights), _dedupe(risks), _dedupe(actions)


def _render_markdown(report) -> str:
    counts = report["counts"]["trend"]
    latest_alerts = counts["latest_alerts"]
    delta = counts["alerts_delta"]
    delta_text = "" if delta is None else f"，较上周 {delta:+d} 条"
    lines = [
        f"# 视频内容飞轮周报（{report['week_start']} ~ {report['week_end']}）",
        "",
        f"> 近 {report['weeks_requested']} 周：有告警周 {counts['weeks_with_alerts']}/{counts['weeks']} · "
        f"告警合计 {counts['alerts_total']} 条；本周 {latest_alerts} 条{delta_text}。",
        f"> 指标口径：知验台 `{report['ontology']['domain']}` · 模板 `{report['ontology']['template_name']}` v{report['ontology']['template_version']} · "
        f"发布 v{report['ontology']['publication_version']} · digest `{report['ontology']['digest'][:16]}…`",
        f"> 来源信任：仅 `fetch:<platform>` / `manual:*` 快照入统计；已排除不可信快照 "
        f"{report.get('source_policy', {}).get('excluded_rows_total', 0)} 条。",
        "",
        "## 本周结论",
        "",
        f"- 产出：{report['output']['slots_ok']}/{report['output']['slots_total']} 槽有数据",
        f"- 质量：证据 {_fmt_rate(report['quality'].get('evidence_coverage'))} · "
        f"过审 {_fmt_rate(report['quality'].get('review_pass_rate'))} · "
        f"快照成功率 {_fmt_rate(report['quality'].get('snapshot_ok_rate'))}",
        f"- 闭环：快照覆盖 {_fmt_rate(report['loop'].get('snapshot_coverage'))} · "
        f"有效复盘结论 {_fmt_num(report['loop'].get('lessons_active'))}",
        "- 效果：" + ("；".join(_platform_effect_line(p) for p in report["platforms"])
                    if report["platforms"] else "本周无平台快照"),
        "",
    ]
    if report["highlights"]:
        lines += ["## 亮点", ""] + [f"- {h}" for h in report["highlights"]] + [""]
    if report["attention"]:
        lines += [f"## 需关注告警（{len(report['attention'])} 条）", ""]
        for a in report["attention"]:
            line = f"- {a['metric_name']} · {a['scope']} · {a['display']}"
            if a.get("band"):
                line += f"（基线带 {a['band'][0]} ~ {a['band'][1]}）"
            lines.append(line)
        lines.append("")
    lines += [
        "## 平台维度对比",
        "",
        "| 平台 | 本周互动率 | 上周 | 环比 | 基线 | 状态 | 告警周 / 告警数 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    if report["platforms"]:
        for p in report["platforms"]:
            base = "—" if p["baseline_median"] is None else (
                f"{_fmt_rate(p['baseline_median'])}（{p['baseline_days']} 天）"
            )
            lines.append(
                f"| {p['platform']} | {_fmt_rate(p['latest'])} | {_fmt_rate(p['previous'])} | "
                f"{_fmt_delta(p['delta'])} | {base} | {_state_cn(p['state'])} | "
                f"{p['alert_weeks']} 周 / {p['alerts_total']} 条 |"
            )
    else:
        lines.append("| — | — | — | — | — | — | — |")
    lines += ["", "## 建议动作", ""]
    lines += [f"{i + 1}. {a}" for i, a in enumerate(report["actions"])]
    lines.append("")
    return "\n".join(lines)


def build_weekly_report(anchor=None, weeks=4, now=None) -> dict:
    """生成周报（只读、确定性）：anchor 缺省为上一完整自然周。"""
    now_dt = metrics_core._parse_now(now)
    if anchor is None:
        anchor = default_report_anchor(now_dt)
    trend = metrics_core.build_trend(weeks=weeks, anchor=anchor, now=now_dt)
    score = metrics_core.build_scorecard(anchor=anchor, now=now_dt)
    latest = trend["weeks"][-1]
    platforms = _platform_rows(trend)
    highlights, risks, actions = _build_insights(
        latest, platforms, trend["counts"], latest["quality"], latest["loop"]
    )
    report = {
        "version": WEEKLY_REPORT_VERSION,
        "ontology": ontology.publication_meta(),
        "anchor": trend["anchor"],
        "week_start": latest["week_start"],
        "week_end": latest["week_end"],
        "weeks_requested": trend["weeks_requested"],
        "verdict": _verdict(trend["counts"]),
        "counts": {"trend": trend["counts"], "scorecard": score["counts"]},
        "output": latest["output"],
        "quality": latest["quality"],
        "loop": latest["loop"],
        "snapshots": latest["snapshots"],
        "platforms": platforms,
        "attention": latest["alerts"],
        "source_policy": trend["source_policy"],
        "highlights": highlights,
        "risks": risks,
        "actions": actions,
    }
    report["markdown"] = _render_markdown(report)
    return report


def _row_to_item(row) -> dict:
    d = dict(row)
    try:
        summary = json.loads(d.get("summary") or "{}")
    except ValueError:
        summary = {}
    return {
        "id": d["id"],
        "created_at": d.get("created_at"),
        "trigger": d.get("trigger") or "cli",
        "anchor": d.get("anchor"),
        "week_start": d.get("week_start"),
        "week_end": d.get("week_end"),
        "weeks": d.get("weeks"),
        "ok": bool(d.get("ok")),
        "error": d.get("error"),
        "alerts_count": d.get("alerts_count"),
        "alerts_delta": d.get("alerts_delta"),
        "summary": summary,
        "markdown": d.get("markdown") or "",
    }


def generate_weekly_report(anchor=None, weeks=4, trigger="cli", force=False,
                           now=None) -> dict:
    """生成并落库周报；同周默认幂等（not_due=true）。"""
    weeks = metrics_core._trend_validate_weeks(weeks)
    now_dt = metrics_core._parse_now(now)
    if anchor is None:
        anchor = default_report_anchor(now_dt)
    w = metrics_core.week_window(anchor, now=now_dt)
    if not isinstance(trigger, str) or not trigger.strip():
        trigger = "cli"
    trigger = trigger.strip()
    conn = database.get_connection()
    try:
        if not table_exists(conn, "weekly_reports"):
            return {"ok": False, "error": "schema_missing"}
        if not force:
            existing = conn.execute(
                "SELECT * FROM weekly_reports WHERE week_start = ? AND ok = 1"
                " ORDER BY id DESC LIMIT 1",
                (w["week_start"],),
            ).fetchone()
            if existing is not None:
                return {
                    "ok": True,
                    "not_due": True,
                    "reason": "already_generated",
                    "version": WEEKLY_REPORT_VERSION,
                    "report": _row_to_item(existing),
                }
        report = build_weekly_report(anchor=anchor, weeks=weeks, now=now_dt)
        created_at = now_dt.astimezone(timezone.utc).isoformat()
        summary = {k: v for k, v in report.items() if k != "markdown"}
        cur = conn.execute(
            "INSERT INTO weekly_reports (created_at, trigger, anchor, week_start, week_end,"
            " weeks, ok, error, alerts_count, alerts_delta, summary, markdown)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                created_at, trigger, report["anchor"], report["week_start"], report["week_end"],
                report["weeks_requested"], 1, None,
                report["counts"]["trend"]["latest_alerts"],
                report["counts"]["trend"]["alerts_delta"],
                json.dumps(summary, ensure_ascii=False), report["markdown"],
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM weekly_reports WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {
            "ok": True,
            "not_due": False,
            "version": WEEKLY_REPORT_VERSION,
            "report": _row_to_item(row),
        }
    finally:
        conn.close()


def list_weekly_reports(limit=REPORT_DEFAULT_LIMIT) -> dict:
    """周报读面（新→旧）：{ok, version, total, count, latest, reports}；缺表按空历史返回。"""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > REPORT_MAX_LIMIT:
        raise ValueError("invalid_limit")
    base = {
        "ok": True,
        "version": WEEKLY_REPORT_VERSION,
        "total": 0,
        "count": 0,
        "latest": None,
        "reports": [],
    }
    try:
        conn = database.get_connection()
        try:
            if not table_exists(conn, "weekly_reports"):
                return base
            total = int(conn.execute("SELECT COUNT(*) AS c FROM weekly_reports").fetchone()["c"])
            rows = conn.execute(
                "SELECT * FROM weekly_reports ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 读面异常按空历史返回
        return base
    reports = [_row_to_item(r) for r in rows]
    base.update({
        "total": total,
        "count": len(reports),
        "latest": reports[0] if reports else None,
        "reports": reports,
    })
    return base


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mcp_server.content_loop.weekly_report",
        description="舰队日节奏周报入口：生成并落库周报（同周幂等，--force 可重生成）",
    )
    parser.add_argument("--db", default=None, help="VAAS sqlite 路径（默认 VAAS_DB_PATH / data/vaas.db）")
    parser.add_argument("--anchor", default=None,
                        help="周内任意一天 YYYY-MM-DD；缺省为上一完整自然周")
    parser.add_argument("--weeks", type=int, default=4, help="趋势回看周数 1..12（默认 4）")
    parser.add_argument("--force", action="store_true", help="同一周已有周报时仍追加生成一期")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.db:
        db_path = Path(args.db)
        os.environ["VAAS_DB_PATH"] = str(db_path)
        database.DB_PATH = db_path
    database.init_schema()
    try:
        out = generate_weekly_report(
            anchor=args.anchor, weeks=args.weeks, trigger="cli", force=args.force,
        )
    except ValueError as exc:
        out = {"ok": False, "error": str(exc)}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())