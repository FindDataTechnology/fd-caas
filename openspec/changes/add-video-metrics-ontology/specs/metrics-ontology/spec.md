# metrics-ontology

## ADDED Requirements

### Requirement: 指标定义来自知验台发布快照

fd-caas MUST 从 `content_loop/ontology_snapshot.json`（知验台 `video-metrics` 发布载荷）加载并校验 24 项指标定义，
不得在代码中另维护一份硬编码定义；校验失败 MUST fail-closed（不静默回退到内置列表）。

#### Scenario: 校验发布快照

- **WHEN** 加载随仓快照；篡改 digest、domain、移除某指标 `formula`、将 layer 改为不存在的值
- **THEN** 合法快照得到 domain=video-metrics / template=data-ontology / publication_version≥1 / 64 位 digest /
  24 metrics / 4 layers / 37 relationships，`engagement_rate` 的 `ontology_ref` 为
  `fd-caas.content.engagement_rate@1`；任一篡改均抛出 `OntologyError`

### Requirement: 工具与报告携带口径发布元数据

`metric_dictionary` / `build_scorecard` / `build_trend` / `build_weekly_report` 的返回 MUST 顶层带 `ontology`
元数据（domain/template/publication_version/digest）；scorecard 行 MUST 带 `metric_id`、`ontology_ref` 与 `formula`；
周报 Markdown MUST 在顶部写明口径 domain、模板版本、发布版本与 digest；`metric_dictionary` 每次返回深拷贝。

#### Scenario: 体检、趋势与周报

- **WHEN** 对空库调用 `build_scorecard(anchor="2026-12-30")`、`build_trend(weeks=2, anchor="2026-12-30")`、
  `build_weekly_report(anchor="2026-12-30", weeks=2)`
- **THEN** 三者 `ontology` 与 `ontology.publication_meta()` 一致；周报 Markdown 含「指标口径：知验台 `video-metrics`」、
  「发布 v1」与 digest 前 16 位；体检 `engagement_rate` 行带 `fd-caas.content.engagement_rate@1`

### Requirement: 快照同步校验与原子替换

`ontology.sync_snapshot(url, token)` MUST 先校验拉取载荷，再原子替换目标文件；校验失败 MUST 保持旧文件不变。
`scripts/sync_content_ontology.py` MUST 要求 `--url`/`ZHIYANTAI_ONTOLOGY_URL` 与令牌环境变量。

#### Scenario: 同步失败不覆盖

- **WHEN** 目标文件已有内容，`pull_payload` 返回篡改载荷后调用 `sync_snapshot`；随后返回合法载荷再调用
- **THEN** 第一次抛 `OntologyError` 且目标文件原样不变；第二次返回 ok=true 与 publication_version/digest/metrics=24，
  文件内容为合法载荷
