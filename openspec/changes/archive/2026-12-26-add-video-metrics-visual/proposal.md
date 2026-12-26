---
lane: deep
stories: [us-cvl-metrics-visual]
---

# Proposal: add-video-metrics-visual

## Why

`add-video-metrics-trend` 让控制台能看到近 N 周的周次表格与告警增减，但仍然是数字表格：
看不出哪个平台的互动率在往下掉、从哪一周开始掉、离 28 天基线还有多远，也看不到每周告警的柱状走势。
本期为趋势读面补 `series`（平台维度对比数据）与 Canvas 折线图 / 告警柱状图 / 平台对比表，
不新增阈值、不新增表、不新增工具。

## What Changes

- `content_loop/metrics.py`：`build_trend` 顶层新增 `series`：
  - `weeks`：每周 `{week_start, week_end, is_anchor_week, alerts_count}`，与既有 `weeks` 窗口逐项对齐
  - `platforms`：按平台名升序的平台维度对比，每平台含 `points`（每周 `week_start/week_end/
    engagement_rate_median/baseline_median/baseline_days/state/alerts_count`）、`latest`、`previous`、
    `delta`（`latest - previous`，仅 1 周或缺失时为 `None`）、`baseline_median`、`baseline_days`、`state`、
    `alert_weeks`（该平台 `scope="platform:<name>"` 告警数 >0 的周数）、`alerts_total`、
    `best`/`worst`（`{week_start, value}`，无数据为 `None`）
- 控制台 `templates/console/index.html`：`#trend` 区块新增平台互动率折线图（Canvas，每平台实线互动率 +
  虚线基线）、每周需关注告警数柱状图（Canvas）与「平台维度对比」表（平台 / 最新周互动率 / 上周 / 环比变化 /
  基线 / 最新状态 / 告警周 / 告警数 / 最佳·最差周），零外链；`GET /api/content/trend` 响应随模块带 `series`
- 单测、故事探针 `story_probe_metrics_visual.py`（3 场景）、蓝图 v19 新增 `us-cvl-metrics-visual`。

## Non-Goals

- 不新增/修改指标定义、阈值策略、28 天基线口径或 `build_trend` 既有字段语义；不新增工具、表或写路由。
- 不引入外部图表库或任何 `http://` / `https://` 外链（纯内联 Canvas 2D 绘制）。
- 不改控制台周次切换与其它读面行为。
