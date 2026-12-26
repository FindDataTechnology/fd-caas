# metrics-ontology

## ADDED Requirements

### Requirement: 快照来源信任门禁来自已发布本体

fd-caas 的默认统计读面 MUST 按知验台已发布 `video-metrics` 本体的 `trust_levels` 与 `excluded_sources` 过滤
`metrics_snapshots`：只接受 `fetch:<platform>`（必须与行 platform 一致）与 `manual:*`；`demo:*`、`seed:*`
优先判定为排除；空来源与未知来源 MUST fail-closed。策略函数 MUST 每次从当前快照文件推导（快照变更后缓存失效），
不得在业务代码另写一份来源白名单。

#### Scenario: 来源判定

- **WHEN** 对 `demo:mock` / `seed:1` / `fetch:douyin`（platform=xiaohongshu）/ `fetch:weibo` / 空来源分别调用判定
- **THEN** 前四者与空来源均为不可信（`excluded_source` / `untrusted_source` / `missing_source`）；
  `fetch:xiaohongshu`（platform=xiaohongshu）与 `manual:operator` 可信

### Requirement: 默认统计读面排除非信任快照并输出审计

`weekly_review`、`build_scorecard`、`build_trend`、`build_weekly_report`、cadence 九槽、attribution、console
单条最新指标、replay 时间线 MUST 只统计可信快照；`weekly_review`/`build_scorecard` 顶层 MUST 带
`source_policy.window`（`included_rows` / `excluded_rows` / `excluded_by_source` / `excluded_reasons`），
`build_trend` MUST 带 `excluded_rows_total`，周报 Markdown MUST 写明排除条数，控制台 MUST 显示排除计数与单条指标来源。
非信任行 MUST 保留在库中供审计，不得被删除。

#### Scenario: 演示与未登记来源被隔离

- **WHEN** 同一周同时插入可信 `fetch:xiaohongshu` ok 快照与 `demo:mock`/`seed:1`/错平台 `fetch:douyin`/其他平台
  demo 快照，并调用周复盘、体检、趋势、周报、归因/控制台单条、回放、日节奏
- **THEN** 快照成功率与互动率中位数只按可信行计算（ok=1/error=0、中位数 0.16、平台仅 xiaohongshu）；
  `source_policy.window.excluded_rows=5` 且 `excluded_by_source` 正确；各读面均不出现 demo 数值；周报含
  「已排除不可信快照 5 条」；cadence 当日 `metrics_collected` 只计可信 ok 快照

### Requirement: 采集缺省来源与原始查询审计

`collect.collect_metrics` 未显式传 source 时 MUST 记为 `manual:metrics_collect`；显式传入的来源 MUST 原样落库。
`query_metrics` MUST 保留全部行并额外返回 `source_trusted` 与 `source_reason`。

#### Scenario: 缺省来源与 demo 标记

- **WHEN** 不传 source 采集一次，再以 `source="demo:mock"` 采集一次并调用 `query_metrics`
- **THEN** 首行 source 为 `manual:metrics_collect` 且 `source_trusted=true`/`source_reason="ok"`；
  demo 行 `source_trusted=false`/`source_reason="excluded_source"`
