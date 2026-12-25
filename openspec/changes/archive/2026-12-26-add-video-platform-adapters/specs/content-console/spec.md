## ADDED Requirements

### Requirement: 控制台平台健康读面

控制台 HTTP 服务 MUST 新增只读路由 `GET /api/content/platforms`，返回
`{"ok": true, "adapter": {...}, "platforms": [...], "counts": {...}}`（与 `platform_health` 工具同源）。
单页模板 MUST 含「平台健康」区块，加载时 fetch 该路由并展示每平台状态/cookie/适配器版本/提示；全部请求前后各表
行数不变。

#### Scenario: 路由与页面区块

- **WHEN** GET `/api/content/platforms` 并读模板文本
- **THEN** 200，`ok=true`、`platforms` 含 xiaohongshu 与 douyin、各有 `cookie` 与 `circuit`；模板含
  「平台健康」与 `/api/content/platforms`

#### Scenario: 只读约束不变

- **WHEN** 请求 `/api/content/platforms` 前后统计各表行数
- **THEN** 行数不变