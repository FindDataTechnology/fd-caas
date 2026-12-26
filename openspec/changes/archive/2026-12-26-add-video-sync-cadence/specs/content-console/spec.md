## ADDED Requirements

### Requirement: 控制台同步记录读面

控制台 HTTP 服务 SHALL 提供只读路由 `GET /api/content/sync/history?limit=`：`limit` 缺省 20、
MUST 为 1..100 整数，非法 → 400 `{"error":"invalid_limit"}`；对该路径发 POST → 405
`{"error":"method_not_allowed"}`。`POST /api/content/sync` MUST 以 `trigger="console"` 写运行记录。
首页模板 MUST 含「同步记录」区块与 `/api/content/sync/history`，展示触发来源（控制台按钮 / MCP 工具 /
日节奏脚本 / 舰队日节奏）、全部成功/部分完成/未执行状态、计数、过滤条件、跳过平台与失败摘要，
并随 `loadAll()` 刷新。

#### Scenario: 同步记录路由与首页卡片

- **WHEN** 起控制台（port=0）后 GET `/api/content/sync/history`（limit=缺省/5/1、非法 0/101/abc/5.5）、
  POST `/api/content/sync/history`、POST `/api/content/sync`、再 GET `/api/content/sync/history` 与 GET `/`
- **THEN** 正常 limit 返回 200 JSON（`ok=true`、`total`、`count`、`latest`、`runs`，`runs` 倒序且最新
  run 的 `trigger=="console"`）；非法 limit 400 `{"error":"invalid_limit"}`；POST history 405
  `{"error":"method_not_allowed"}`；首页 HTML 含 `同步记录`、`/api/content/sync/history` 与触发来源文案，
  且不含 `http://` / `https://` 外链
