# metrics-system Specification

## Purpose
视频内容闭环的指标体系：四层指标字典（产出 / 质量 / 效果 / 闭环）、派生效果指标（互动率等 5 项）、
28 天滚动基线带与阈值判定、按自然周（Asia/Shanghai）的复盘读面——让每一轮迭代对照同一套口径与基线，
看出哪里变好、哪里变差、下轮改什么。

## Requirements

### Requirement: 四层指标字典

`metric_dictionary()` MUST 返回 `{version, layers, metrics, counts}`：`layers` 恰为 `output` / `quality` /
`effect` / `loop` 四层（顺序固定）；`metrics` 恰 24 条且 `key` 全局唯一；9 个产出槽位 MUST 全在 `output` 层；
`effect` 层的 `engagement_rate.definition` MUST 写明公式 `(likes + comments + collects + shares) / views`。

#### Scenario: 四层字典 24 条且字段齐全

- **WHEN** 调 `metric_dictionary()`
- **THEN** `[l["key"] for l in layers] == ["output","quality","effect","loop"]`、`len(metrics) == 24`、
  key 无重复、每条含 `key` / `name` / `layer` / `definition` / `unit` / `grain` / `window` / `sources` /
  `owner` / `polarity` / `threshold_policy` 十一字段、`counts == {"total":24,"by_layer":{"output":9,
  "quality":3,"effect":10,"loop":2}}`

#### Scenario: 九槽在产出层且互动率公式写明

- **WHEN** 按层筛 `metrics`
- **THEN** `output` 层 9 条 key 恰为九槽固定顺序（topics_picked / scripts_done / clips_rendered /
  issues_caught / distributions_done / replies_sent / leads_found / metrics_collected / lessons_distilled），
  `effect` 层含 `engagement_rate` 且其 `definition` 含 `(likes + comments + collects + shares) / views`

### Requirement: 派生效果指标

`derive_effect_metrics(metrics)` MUST 接受含 `views`、`likes`、`comments`、`collects`、`shares` 五键的
Mapping，返回五项基础值 + 五个派生率（`round(分子 / views, 4)`）；`views == 0` 时五个率 MUST 全为 `None`；
缺键、bool、非数字、负数或非有限数 MUST 抛 `ValueError("invalid_metrics")`。

#### Scenario: 标准样例五率正确

- **WHEN** 调 `derive_effect_metrics({"views":1000,"likes":100,"comments":20,"collects":30,"shares":10})`
- **THEN** `engagement_rate == 0.16`、`like_rate == 0.1`、`comment_rate == 0.02`、`collect_rate == 0.03`、
  `share_rate == 0.01`

#### Scenario: 零播放不除零

- **WHEN** 调 `derive_effect_metrics({"views":0,"likes":0,"comments":0,"collects":0,"shares":0})`
- **THEN** 五个派生率全为 `None`，五项基础值原样返回

#### Scenario: 坏输入被拒

- **WHEN** 入参缺 `views`、或 `likes=True`（bool）、或 `likes="100"`、或 `likes=-1`
- **THEN** 均抛 `ValueError("invalid_metrics")`

### Requirement: 基线带与阈值判定

`evaluate_metric(metric_key, value, *, baseline_median=None, baseline_days=0)` MUST 按字典的
`threshold_policy` 判 `state` 并返回固定字段；`baseline_band` 策略 MUST 用基线中位数 ±30% 的健康带，
基线不足 28 天（或 median 缺失）只记不判；未知 `metric_key` MUST 抛 `ValueError("unknown_metric")`。

#### Scenario: 基线带三态

- **WHEN** 以 `baseline_median=0.10, baseline_days=30` 调 `evaluate_metric("engagement_rate", v)`，v 分别取 0.10 / 0.05 / 0.30
- **THEN** state 依次为 `"healthy"` / `"alert"` / `"above_baseline"`，`band == [0.07, 0.13]`，返回含
  `metric` / `value` / `state` / `policy` / `polarity` / `band` / `baseline_median` / `baseline_days`

#### Scenario: 基线不足 28 天只记不判

- **WHEN** 调 `evaluate_metric("engagement_rate", 0.5, baseline_median=0.10, baseline_days=10)`
- **THEN** `state == "no_baseline"` 且 `band is None`

#### Scenario: floor 与 record_only 与未知指标

- **WHEN** 依次调 `evaluate_metric("evidence_coverage", 0.5)`、`evaluate_metric("topics_picked", 3)`、
  `evaluate_metric("nope", 1)`
- **THEN** 依次得到 `state == "alert"`（低于 floor 1.0）、`state == "no_policy"`、抛
  `ValueError("unknown_metric")`

### Requirement: 自然周窗口

`week_window(anchor=None, now=None)` MUST 按 Asia/Shanghai 自然周（周一 00:00 至下周一 00:00，左闭右开）
给出 `{anchor, week_start, week_end, window}`；`anchor` 非法 MUST 抛 `ValueError("invalid_day")`。

#### Scenario: 跨年周与次周切分

- **WHEN** 分别调 `week_window(anchor="2026-12-30")` 与 `week_window(anchor="2027-01-06")`
- **THEN** 前者 `week_start == "2026-12-28"`、`week_end == "2027-01-03"`、`window == {"start":
  "2026-12-27T16:00:00+00:00","end":"2027-01-03T16:00:00+00:00"}`；后者 `week_start == "2027-01-04"`、
  `week_end == "2027-01-10"`，两窗口不重叠

#### Scenario: 非法锚点被拒

- **WHEN** 调 `week_window(anchor="bad-day")`
- **THEN** 抛 `ValueError("invalid_day")`

### Requirement: 自然周复盘读面

`weekly_review(anchor=None, now=None)` MUST 返回 `{version, anchor, week_start, week_end, window, output,
effect, quality, loop, evaluations}`；`output.slots` 九条为整周合计（源表无行 → `no_data` / `None` /
`无数据`）；空库 MUST 不抛错；只读。

#### Scenario: 整周合计与平台中位数

- **WHEN** 造数后调 `weekly_review(anchor="2026-12-30")`
- **THEN** `week_start == "2026-12-28"`、`week_end == "2027-01-03"`、九槽 `value` 等于按周窗口直接计数、
  源表有行而周内 0 条时 `value == 0` / `status == "ok"`、`effect.platforms["xiaohongshu"]["items"] == 1`
  且 `engagement_rate_median == 0.16`、`quality` 含 evidence_coverage / review_pass_rate /
  snapshot_ok_rate、`loop` 含 snapshot_coverage / lessons_active、`evaluations` 中 `metric ==
  "engagement_rate"` 且 `scope == "platform:xiaohongshu"` 的 `state == "no_baseline"`

#### Scenario: 空库全无数据不抛错

- **WHEN** `init_schema` 后空库调 `weekly_review(anchor="2026-12-30")`
- **THEN** 九槽 `status == "no_data"`、`value is None`、`display == "无数据"`、`effect.platforms == {}`、
  `quality` 与 `loop` 各值全为 `None`

#### Scenario: 两周数据互不串周

- **WHEN** 同一批数据分别调 `weekly_review(anchor="2026-12-30")` 与 `weekly_review(anchor="2027-01-06")`，
  以及传非法 anchor
- **THEN** 后一周为 `week_start == "2027-01-04"`、`week_end == "2027-01-10"`，两周窗口不重叠、数据不串周；
  非法 anchor 抛 `ValueError("invalid_day")`
