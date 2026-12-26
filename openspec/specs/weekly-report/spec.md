# weekly-report Specification

## Purpose
把周体检（指标体检 + 多周趋势）合成可存档、可定时产出的周报：本周结论、亮点、需关注告警、平台维度对比、
建议动作与 Markdown；同一自然周默认幂等落库，供控制台、本地工具与舰队日节奏 CLI 使用。

## Requirements

### Requirement: 周报合成与 Markdown

系统 SHALL 提供只读 `weekly_report.build_weekly_report(anchor=None, weeks=4, now=None)`：anchor 缺省为上一完整
自然周周日；复用 `build_trend` 与 `build_scorecard`，输出 `version`、`anchor`、`week_start/week_end`、
`weeks_requested`、`verdict`、`counts`、`output`、`quality`、`loop`、`snapshots`、`platforms`、`attention`、
`highlights`、`risks`、`actions` 与 `markdown`；不写任何表，重复调用一致。

#### Scenario: 空库与默认周

- **WHEN** 空库下调用 `build_weekly_report(anchor="2026-12-30", now="2026-12-30T10:00:00+08:00")` 与缺省 anchor
- **THEN** 前者 week_start=2026-12-28 / week_end=2027-01-03、verdict=clean、counts.trend.weeks=4、
  counts.scorecard.total=24、platforms=[]、attention=[]、highlights 含「本周无指标告警」、risks 含「产出槽无数据 9 个」，
  Markdown 含「# 视频内容飞轮周报（2026-12-28 ~ 2027-01-03）」「## 本周结论」「## 建议动作」；缺省 anchor=2026-12-27
  （week_start=2026-12-21 / week_end=2026-12-27）；非法 weeks 抛 `invalid_weeks`、非法 anchor 抛 `invalid_day`；不写表

#### Scenario: 两周样本周报与 Markdown

- **WHEN** 2026-11-16 起基线 0.16、上一周 0.16、当前周点赞 50（互动率 0.11）时调用
  `build_weekly_report(anchor="2026-12-16", weeks=2)`
- **THEN** verdict=expanding；counts.trend latest_alerts=3 / previous_alerts=0 / alerts_delta=3；platforms 仅
  xiaohongshu（latest=0.11 / previous=0.16 / delta=-0.05 / baseline_median=0.16 / baseline_days=28 /
  state=alert / alert_weeks=1 / alerts_total=3 / best={2026-12-07,0.16} / worst={2026-12-14,0.11}）；
  attention 为 likes / engagement_rate / like_rate；actions 含「优先复盘 xiaohongshu 跌破基线的 3 条告警」与
  「告警较上周增加 3 条」；Markdown 含「## 需关注告警（3 条）」「## 平台维度对比」及
  「| xiaohongshu | 11.0% | 16.0% | -5.0 pp | 16.0%（28 天） | 需关注 | 1 周 / 3 条 |」

### Requirement: 周报落库幂等与历史读面

系统 SHALL 提供 `generate_weekly_report(anchor=None, weeks=4, trigger="cli", force=False, now=None)` 把报告写入
`weekly_reports`：同一 `week_start` 已有 ok=1 周报时默认幂等返回 `{ok:true,not_due:true,reason:"already_generated",report}`，
`force=True` 追加新一期，缺表返回 `{ok:false,error:"schema_missing"}`。`list_weekly_reports(limit=10)` SHALL
按新→旧返回 `{ok,version,total,count,latest,reports}`，非法 limit 抛 `invalid_limit`。

#### Scenario: 首次生成、同周幂等与 force 追加

- **WHEN** 对带样本的库以 now="2026-12-30T10:00:00+08:00" 调 `generate_weekly_report(trigger="cli")`，再以
  trigger="console" 同周调用，再以 force=True 调用；然后查 `list_weekly_reports(limit=5)`
- **THEN** 首次 ok=true / not_due=false、report 行字段含 created_at/trigger/anchor/week_start/week_end/weeks/ok/error/alerts_count/alerts_delta/summary/markdown 且 report.week_start=2026-12-21、week_end=2026-12-27、trigger=cli、
  created_at=2026-12-30T02:00:00+00:00，weekly_reports 仅 +1 且其他表行数不变；第二次 ok=true / not_due=true /
  reason=already_generated、返回原 id 且 trigger 仍为 cli、不增行；force 调用 ok=true / not_due=false、新 id、
  trigger=console；列表 total=2、latest 为最新、顺序新→旧；非法 limit（0/101/True/"5"）抛 invalid_limit

#### Scenario: 缺表与跨周生成

- **WHEN** 删除 `weekly_reports` 表后调 `list_weekly_reports()` 与 `generate_weekly_report(anchor="2026-12-30")`；
  另库分别以 anchor=2026-12-16 与 anchor=2026-12-23 生成，再以 anchor=2026-12-27 生成
- **THEN** 缺表读面返回 total=0 / count=0 / latest=null / reports=[]，写入返回 `{ok:false,error:"schema_missing"}`；
  两个自然周各自生成成功（week_start=2026-12-14 与 2026-12-21），第三周内 anchor 命中同周返回 not_due=true 且 id 等于第二期；列表 total=2

### Requirement: 周报 CLI 与本地工具入口

系统 SHALL 提供 CLI 模块 `mcp_server.content_loop.weekly_report`（`--db/--anchor/--weeks/--force`）与脚本
`scripts/content_weekly_report.py`：成功输出 JSON 且退出码 0，非法参数输出 `{"ok":false,"error":...}` 且退出码 1；
并 SHALL 提供只读本地工具 `metrics_weekly_report(anchor=None, weeks=4)`（非法参数返回 `{ok:false,error}`），
hosted 形态 MUST NOT 注册，stdio 工具总数 MUST 为 62（content-loop 32）。

#### Scenario: CLI 幂等与脚本子进程

- **WHEN** 调 `weekly_report.main(["--db",...,"--anchor","2026-12-23"])` 两次、带 `--force` 一次，
  以及脚本子进程 `scripts/content_weekly_report.py --db <fresh> --anchor 2026-12-23` 两次；另调非法 anchor 与 weeks=0
- **THEN** 首次 rc=0 且 JSON ok=true / not_due=false、report.week_start=2026-12-21、trigger=cli，Markdown 含
  「# 视频内容飞轮周报（2026-12-21 ~ 2026-12-27）」；同周再跑 rc=0 且 not_due=true / reason=already_generated；
  `--force` rc=0 且 not_due=false；脚本子进程首次 rc=0 / trigger=cli、第二次 not_due=true；非法 anchor 与
  weeks=0 均 rc=1 且 error 分别为 invalid_day / invalid_weeks

#### Scenario: 只读周报工具与注册面

- **WHEN** 调 `tools.metrics_weekly_report(anchor="2026-12-30", weeks=2)`、非法 anchor / weeks；检查工具注册面
- **THEN** 正常返回 ok=true、version=1、week_start=2026-12-28、weeks_requested=2 与 Markdown 标题，且调用前后
  各表行数不变；非法 anchor 返回 `{ok:false,error:"invalid_day"}`、非法 weeks 返回 `{ok:false,error:"invalid_weeks"}`；
  `main.py` 注册 `metrics_weekly_report`，`tool-surface.json` 的 content-loop 组 32 工具且含该工具
