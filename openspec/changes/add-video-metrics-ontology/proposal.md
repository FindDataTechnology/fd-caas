---
lane: deep
stories: [us-cvl-metrics-ontology]
---

# Proposal: add-video-metrics-ontology

## Why

视频内容闭环的 24 项指标定义此前硬编码在 `content_loop/metrics.py` 里：跨系统无法保证口径一致，Agent 与被
使用者要读代码才能知道某个指标的含义、公式、来源与边界。知验台是专门的 Ontology 系统，指标语义应放在
知验台发布版本中，fd-caas 作为消费方携带 `metric_id@version` 与发布 digest，让控制台、周报与工具展示可追溯口径。

## What Changes

- 知验台侧（另仓 law-bench-internal / change add-video-metrics-ontology）：`data-ontology` 模板补 `metric` 闭集
  entity_type，发布 `video-metrics` 子域 v1（4 个层概念 + 24 个 `fd-caas.content.*` 指标 + 37 条关系）。
- fd-caas 新增 `content_loop/ontology.py` 与 `ontology_snapshot.json`：加载知验台 distribution 拉取快照，
  校验 domain/template/digest/24 指标必需 attrs/layer 概念；`sync_snapshot` 经 `X-Consumer-Token` 拉取并原子替换，
  校验失败不覆盖旧快照。新增 `mcp-server/scripts/sync_content_ontology.py`。
- `content_loop/metrics.py`：删除本地硬编码的 24 指标定义，`METRIC_DEFS = ontology.metric_defs()`；
  `metric_dictionary()` / `build_scorecard()` / `build_trend()` 顶层新增 `ontology` 元数据；scorecard 行透传
  `metric_id` / `ontology_ref` / `formula`。`weekly_report.py` JSON 带 `ontology`，Markdown 顶部写口径版本与 digest。
- 控制台：新增只读 `GET /api/content/ontology`；首页新增「指标本体（知验台）」区块（发布版本/digest/分层/
  每项定义、公式、来源、排除来源、边界），体检标题展示口径发布版本。
- 不新增 MCP 工具、不改 schema（stdio 保持 62 / content-loop 32 / hosted 23）。

## Non-Goals

- 不在 fd-caas 另建指标登记处或平行本体；所有定义只来自知验台发布快照。
- 不在本期强制来源分级过滤：`trust_levels`/`excluded_sources` 已进入本体定义，但演示数据隔离实现另行推进。
- 不宣称平台真实抓取已验证：`data_source_verified_at` 保持 `null`。
