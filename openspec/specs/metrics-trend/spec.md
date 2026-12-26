# metrics-trend Specification

## Purpose
把单周指标体检扩展为自然周粒度的多周趋势读面：回看近 N 周每周的产出、质量、闭环、效果层摘要
与需关注告警，并汇总告警增减，支撑持续迭代判断。

## Requirements

### Requirement: 多周指标趋势读面

系统 SHALL 提供 `metrics.build_trend(weeks=4, anchor=None, now=None)`，以 anchor 所在自然周为终点按时间
升序回看 `weeks` 周（1..12 的非 bool 整数，非法抛 `invalid_weeks`；anchor 非法抛 `invalid_day`）。
每周 MUST 复用 `weekly_review` 与 `build_scorecard` 并给出 `week_start/week_end/is_anchor_week`、
产出九槽、`snapshots`、平台互动率中位数与状态、质量三率、闭环两项、`by_state`、`alerts_count` 与
`alerts` 明细。顶层 MUST 含 `version`、`anchor`、`weeks_requested`、`weeks`、`platforms` 与
`counts{weeks, weeks_with_alerts, alerts_total, latest_alerts, previous_alerts, alerts_delta}`。

#### Scenario: 空库与非法参数

- **WHEN** 空库下调用 `build_trend(weeks=2, anchor="2026-12-30")`，以及非法 weeks（0/13/True/"4"）与非法 anchor "bad"
- **THEN** 返回时间升序 2 周（2026-12-21、2026-12-28，仅后者 `is_anchor_week=true`），每周 24 指标
  `{"no_value":24}`、0 告警、`platforms={}`；非法 weeks 抛 `invalid_weeks`、非法 anchor 抛 `invalid_day`

### Requirement: 周次告警变化与只读容错

`counts.latest_alerts` MUST 为最后一周告警数、`previous_alerts` 为倒数第二周告警数、`alerts_delta` 为二者之差；
仅 1 周时后两者 MUST 为 `None`。`build_trend` MUST 只读（不写任何表）、缺表容错，同一数据重复调用 MUST 一致。

#### Scenario: 两周样本告警收敛或扩大

- **WHEN** 2026-11-16 起基线互动率 0.16、上一周 0.16、当前周点赞 50（互动率 0.11），调用
  `build_trend(weeks=2, anchor="2026-12-16")` 两次
- **THEN** 上一周 0 告警且 xiaohongshu `no_baseline`（baseline_days=21）；当前周 3 条告警（likes /
  engagement_rate / like_rate，基线带 `[0.112,0.208]`）、xiaohongshu `alert`（baseline_days=28）；
  `counts` 为 weeks=2、weeks_with_alerts=1、alerts_total=3、latest_alerts=3、previous_alerts=0、alerts_delta=3；
  两次一致且各表行数不变
