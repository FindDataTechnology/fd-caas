# metrics-scorecard Specification

## Purpose
把 M11 的四层 24 项指标字典与周复盘判定汇总成一张只读的「指标体检」scorecard：每一项给出本周当前值、
判定状态，效果层附按平台的 28 天基线带判定，并汇总需要关注的告警项，供控制台与智能体共同使用。

## Requirements

### Requirement: 四层指标体检读面

系统 SHALL 提供 `metrics.build_scorecard(anchor=None, now=None)`，复用 `weekly_review` 与
`evaluate_metric`，按产出层 9 / 质量层 3 / 效果层 10 / 闭环层 2 输出 24 项指标；每项 MUST 给出
`key/name/layer/unit/owner/definition/value/display/state`，效果层 MUST 带 `platforms` 明细；返回 MUST 含
`counts{total,by_layer,by_state,alerts}`、`layers`、`evaluations`、`attention`。产出层有值为 `no_policy`、
无值为 `no_value`；质量/闭环状态 MUST 与 `weekly_review` 周评估一致。

#### Scenario: 空库 24 指标全部无值

- **WHEN** 空库（无 content_items / metrics_snapshots / content_notes）下调用 `build_scorecard("2026-12-30")`
- **THEN** 返回四层 24 指标（9/3/10/2）、`counts.by_state == {"no_value": 24}`、`alerts=0`、`attention=[]`、
  `evaluations` 5 条周评估全 `no_value`；每项 `value=None display="—" state="no_value"`；效果层 `platforms={}`

#### Scenario: 有样本四层取值与状态

- **WHEN** 在 2026-12-28~2027-01-03 周窗口与回看 28 天造样本后调用 `build_scorecard("2026-12-30")`
- **THEN** 产出九槽取值正确且状态 `no_policy`；质量层 `evidence_coverage` 低于 floor 判 `alert`、
  `snapshot_ok_rate` 达 0.9 判 `healthy`、无 review 判 `no_policy`；闭环层 `snapshot_coverage` 沿用周评估
  口径（有值 `no_baseline`）、`lessons_active` 有值 `no_policy`；`by_state` 与每项状态逐项一致

### Requirement: 效果层基线判定与需关注告警

效果层 10 项（5 基础 + 5 派生）SHALL 按平台取本周每个 `(item, platform)` 最新 ok 快照的中位数，
并以回看 28 天同口径中位数与 `evaluate_metric` 判定（`healthy / above_baseline / below_baseline / alert / no_baseline`）；
任一平台 `alert` 时总体状态 MUST 为 `alert`，否则按 `below_baseline > above_baseline > healthy > no_baseline` 聚合。
`evaluations` MUST 由「平台升序 × 10 效果指标 + 5 个周评估」组成；`attention` MUST 收集所有
`state=="alert"` 的评估项并附 `metric_name/layer/scope/display/band/baseline_median/baseline_days`；
`counts.alerts` MUST 等于 `attention` 长度。

#### Scenario: 平台基线带判定与总体状态

- **WHEN** xiaohongshu / douyin 有 2026-11-30 起的回看基线（互动率 0.10），本周 xiaohongshu 互动率 0.16、
  douyin likes=0 互动率 0.0，调用 `build_scorecard("2026-12-30")` 两次
- **THEN** xiaohongshu `engagement_rate` 为 `above_baseline`（`baseline_days=28`、`band=[0.07,0.13]`），
  douyin `engagement_rate` 为 `alert`；总体 `engagement_rate` 为 `alert`；`views` 总体 `healthy`；
  `evaluations` 共 25 条（2 平台 × 10 + 5 周）；两次调用结果完全一致

#### Scenario: attention 告警汇总

- **WHEN** 在上述样本上读取 `attention` 与 `counts.alerts`
- **THEN** `attention` 恰包含 `("likes","platform:douyin")`、`("engagement_rate","platform:douyin")`、
  `("like_rate","platform:douyin")` 三条，均 `state=="alert"` 且带 `layer=="effect"`、`display` 与 `band=[0.07,0.13]`；
  `counts.alerts == len(attention) == 3`

### Requirement: 指标体检只读、容错与非法日期

`build_scorecard` MUST 为纯只读投影：MUST NOT 写入任何表；缺表 MUST 容错为空数据；同一数据重复调用
MUST 返回完全一致结果。非法 anchor MUST 抛出 `invalid_day`（HTTP 读面映射为 400）。

#### Scenario: 非法日期、缺表容错与只读

- **WHEN** 空库下用非法 anchor `"bad-day"` 调用 `build_scorecard`，比较调用前后各表行数；
  并在有样本库上重复调用两次
- **THEN** 非法 anchor 抛 `invalid_day`；调用前后各表行数不变；重复调用结果完全一致
