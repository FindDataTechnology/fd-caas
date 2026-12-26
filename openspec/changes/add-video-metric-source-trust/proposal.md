---
lane: deep
stories: [us-cvl-metric-source-trust]
---

# Proposal: add-video-metric-source-trust

## Why

知验台 `video-metrics` 本体已经在每项指标上声明 `trust_levels`（平台指标只认 `fetch:<platform>` / `manual:*`）与
`excluded_sources`（`demo:*` / `seed:*`），但 fd-caas 的读路径此前没有执行这层约束：演示或未登记来源的快照仍会
进入快照成功率、互动率中位数、基线告警、周报、归因、回放、控制台单条详情与舰队日节奏。错误数据比缺数据更糟，
必须让本体声明成为可执行的来源门禁，并把被排除的行数透明展示出来。

## What Changes

- `content_loop/ontology.py`：新增 `source_policy()` / `source_status()` / `is_trusted_source()` /
  `summarize_rejected_snapshots()`；规则只从已发布本体快照的 `trust_levels` 与 `excluded_sources` 推导，
  `fetch:<platform>` 必须与快照行 platform 精确匹配，`manual:*` 前缀匹配，`demo:*`/`seed:*` 优先排除，
  未知来源 fail-closed。
- 所有默认统计读面接入来源门禁：`metrics.py`（九槽 `metrics_collected`、`weekly_review`、`build_scorecard`、
  `build_trend`）、`weekly_report.py`、`cadence.py`、`attribution.py`、`console.py`（单条最新指标）、`replay.py`。
  被排除的窗口快照只在 `source_policy` 审计字段里汇总，不参与成功率、中位数、基线、告警或覆盖率的计算。
- 周报/体检/趋势/周报 Markdown 输出 `source_policy`（含 `window`/`baseline`/`excluded_rows_total` 或分周统计）；
  控制台体检元信息显示「仅统计 fetch:<platform>/manual:* 快照，已排除不可信快照 N 条」，趋势元信息显示排除总数，
  单条详情指标显示来源。
- `collect.collect_metrics` 缺省来源记为 `manual:metrics_collect`；显式传入的来源原样落库（便于审计），
  `query_metrics` 返回每条快照的 `source_trusted` 与 `source_reason`，原始列表不静默隐藏任何行。
- 同步更新单测与故事探针 fixture 的来源为 `manual:test`；新增来源策略单测与跨读面排除测试。
- 不新增 MCP 工具、不改 schema、不改知验台发布版本。

## Non-Goals

- 不修改知验台本体内容或发布版本；仍从随仓 snapshot 消费同一份规则。
- 不做数据库删除或数据迁移：非信任快照保留用于审计，只在统计读面排除。
- 不宣称平台真实抓取已验证：`data_source_verified_at` 仍为 `null`。
