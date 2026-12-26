# content-console

## ADDED Requirements

### Requirement: 控制台指标本体读面与区块

控制台 MUST 提供只读 `GET /api/content/ontology` 返回本体文档（`ok`、`ontology`、`layers`、`metrics`、
`relationships`、`snapshot_sha256`）；首页 MUST 有「指标本体（知验台）」区块展示发布版本、digest、四个分层与
每项指标定义/公式/来源/边界；指标体系体检标题 MUST 展示口径发布版本；读路由 MUST 只读、POST MUST 405。

#### Scenario: 本体接口与首页区块

- **WHEN** 起服务后 GET `/` 与 `/api/content/ontology`
- **THEN** `/` 200 且 HTML 含 `id="ontology"`、`/api/content/ontology` 与「指标本体（知验台）」；
  接口 200、`ontology.domain == "video-metrics"`、24 metrics，`engagement_rate` 的 formula 为
  `(likes + comments + collects + shares) / views` 且 `ontology_ref` 为 `fd-caas.content.engagement_rate@1`；
  空库页面显示「口径 知验台 video-metrics 发布 v1」且无 pageerror
