---
lane: deep
stories: [us-cvl-weekly-report]
---

# Proposal: add-video-weekly-report

## Why

`add-video-metrics-scorecard` 与 `add-video-metrics-trend` 已经能把本周体检与近 N 周趋势读出来，但持续迭代还缺
一份「可存档、可定时产出、能直接指导下周动作」的周报：本周结论是什么、有哪些亮点与风险、各平台对比如何、
下周先做什么。本期新增周报合成与落库：只读 `build_weekly_report` 产出结构化报告与 Markdown，
`generate_weekly_report` 按自然周幂等落库，控制台一键生成并查看历史，配本地工具与 CLI 供舰队日节奏每日调用。

## What Changes

- `content_loop/weekly_report.py`：
  - `build_weekly_report(anchor=None, weeks=4, now=None)`：纯只读，anchor 缺省为上一完整自然周周日；
    组合 `metrics.build_trend` 与 `metrics.build_scorecard`，输出 `version`、`anchor`、`week_start/week_end`、
    `weeks_requested`、`verdict`（clean/converging/expanding/stable）、`counts{trend,scorecard}`、`output`、
    `quality`、`loop`、`snapshots`、`platforms`（平台对比摘要）、`attention`、`highlights`、`risks`、`actions`
    与 `markdown`（本周结论 / 亮点 / 需关注告警 / 平台维度对比表 / 建议动作）
  - `generate_weekly_report(anchor=None, weeks=4, trigger="cli", force=False, now=None)`：写 `weekly_reports`；
    同一 `week_start` 已有成功周报时默认幂等返回 `{ok:true, not_due:true, reason:"already_generated", report}`；
    `force=True` 追加新一期；缺表返回 `{ok:false, error:"schema_missing"}`
  - `list_weekly_reports(limit=10)`：新→旧读面 `{ok, version, total, count, latest, reports}`；非法 limit 抛
    `ValueError("invalid_limit")`；缺表按空历史返回
  - CLI 模块 `weekly_report`（`--db/--anchor/--weeks/--force`，JSON 输出 + 退出码）与脚本
    `scripts/content_weekly_report.py`
- 数据库：`database.py` 新增 `weekly_reports` 表与 `(week_start, id)` 索引
- 工具面：新增本地 stdio 工具 `metrics_weekly_report(anchor=None, weeks=4)`（只读）；`tool-surface.json` 登记；
  stdio 61 → 62，content-loop 31 → 32，hosted 保持 23
- 控制台：新增只读 `GET /api/content/reports?limit=` 与写路由 `POST /api/content/reports/generate`（令牌门；
    可选 `anchor` / `weeks` / `force`），首页新增「周报」区块（生成按钮、最新周报 Markdown、历史列表）
- 单测、故事探针 `story_probe_weekly_report.py`（3 场景）、蓝图 v20 新增 `us-cvl-weekly-report`。

## Non-Goals

- 不新增/修改指标定义、阈值策略或 28 天基线口径；周报只复用已有体检与趋势口径，不另设第二套指标。
- 不自动发送周报到外部渠道（消息/邮件）；本期只落库、控制台可见、可被 CLI/工具/舰队日节奏调用。
- 不改既有读面与写动作行为；不引入外部依赖或外链。
