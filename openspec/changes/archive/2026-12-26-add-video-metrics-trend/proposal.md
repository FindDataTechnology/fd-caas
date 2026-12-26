---
lane: deep
stories: [us-cvl-metrics-trend]
---

# Proposal: add-video-metrics-trend

## Why

`add-video-metrics-scorecard` 只回答「本周怎么样」：控制台与 `metrics_scorecard` 给的是单周体检快照。
持续迭代还需要回答「本周相比上周、告警在收敛还是扩大、质量/闭环/效果层在往哪走」。
本期在不新增阈值、不新增表的前提下补多周趋势读面，并让控制台可以切换周次同时查看周复盘、
指标体检与多周趋势。

## What Changes

- `content_loop/metrics.py`：新增 `build_trend(weeks=4, anchor=None, now=None)`（只读、确定性）：
  - `weeks` 必须为 1..12 的非 bool 整数，否则抛 `ValueError("invalid_weeks")`；`anchor` 非法抛 `invalid_day`
  - 以 anchor 所在自然周为终点按时间升序回看 `weeks` 周，每周复用 `weekly_review` + `build_scorecard`
  - 每周返回：`week_start/week_end/is_anchor_week`、产出九槽、`snapshots{ok,error}`、平台互动率中位数 /
    基线 / baseline_days / state / views_median / views_state、质量三率、闭环两项、`by_state`、
    `alerts_count` 与 `alerts` 明细
  - 顶层返回 `version`、`anchor`、`weeks_requested`、`weeks`、`platforms`、`counts{weeks, weeks_with_alerts,
    alerts_total, latest_alerts, previous_alerts, alerts_delta}`（仅 1 周时 previous_alerts 与 alerts_delta 为 null）
- 工具面：新增本地 stdio 工具 `metrics_trend(weeks=4, anchor=None)`（非法参数返回 `{ok:false, error}`）；
  `tool-surface.json` 登记；stdio 60 → 61，content-loop 30 → 31，hosted 保持 23。
- 控制台：新增只读 `GET /api/content/trend?weeks=&anchor=`（weeks 默认 4、非法/越界 400 `invalid_weeks`，
  非法 anchor 400 `invalid_day`，POST 405）；首页新增「多周指标趋势」区块（当前周告警数较上周增减、
  近 N 周表格：产出 / 质量 / 闭环 / 效果层平台互动率与状态 / 需关注告警），并新增周次切换控件
  `#week-anchor` 与「回到本周」按钮，weekly / scorecard / trend 三个读面共用 anchor。
- 单测、故事探针 `story_probe_metrics_trend.py`（3 场景）、蓝图 v18 新增 `us-cvl-metrics-trend`。

## Non-Goals

- 不新增/修改指标定义、阈值策略或 28 天基线口径；不画折线图（本期为周次表格）。
- 不新增数据库表/列，不写任何表（纯只读投影）。
- 不新增控制台写动作，不改其它读路由既有行为。