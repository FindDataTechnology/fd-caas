## MODIFIED Requirements

### Requirement: 只读 HTTP 服务与路由

`create_console_server(...)` MUST 返回 `ThreadingHTTPServer`（`port=0` 时端口非 0；token 缺省随机并挂
`server.console_token`）。读路由只支持 GET：`/` 返回单页 HTML（注入会话令牌）；`/api/content/` 下 `board`、
`item/<id_or_slug>`、`weekly?anchor=`、`inbox?limit=`、`cadence?day=`、`platforms`、`reports?limit=` 返回 JSON；
未知路径或 id → 404 `{"error":"not_found"}`，非法 anchor / limit → 400 `invalid_day` / `invalid_limit`；
读路由 POST 或写路由非 POST → 405；GET 读请求 MUST 只读。写路由见「控制台管理动作路由与令牌门」与
「控制台周报读面与生成路由」。

#### Scenario: 页面与四个 JSON 读面

- **WHEN** 起服务（`port=0`）后 GET `/`、`/api/content/board`、`/api/content/item/<id>`、
  `/api/content/weekly?anchor=2026-12-30`、`/api/content/inbox`、`/api/content/platforms`
- **THEN** `/` 返回 200 且 `Content-Type` 为 `text/html`；board 200 的 `items` / `total` / `counts_by_status`
  与 `content_board()` 一致；item 200 与 `content_item_view()` 关键字段一致；weekly 200 含 `week_start ==
  "2026-12-28"` 与 9 条 `output.slots`；inbox 200 含四键 `counts` 且与 `build_inbox()` 一致；platforms 200
  含 `ok=true`、`adapter`、`platforms`、`counts`

#### Scenario: 错误码与只读

- **WHEN** GET `/api/content/item/nope`、`/nope`、`/api/content/weekly?anchor=bad-day`，再 `POST /`
- **THEN** 依次 404 `{"error":"not_found"}`、404 `{"error":"not_found"}`、400 `{"error":"invalid_day"}`、405
  `{"error":"method_not_allowed"}`；全部 GET 请求前后各表行数不变

### Requirement: 控制台管理动作路由与令牌门

控制台 HTTP 服务 MUST 提供 7 个 POST 写路由，复用既有核心函数与审计、不复制业务判定：
`/api/content/review`、`/api/content/reply/approve`、`/api/content/reply/record`、
`/api/content/platforms/reset`、`/api/content/platforms/probe`、`/api/content/sync`、
`/api/content/reports/generate`。写路由 MUST 校验请求头 `X-VAAS-Console-Token` 与 `server.console_token`
一致（常量时间比较），缺失、不符或令牌为空 → 403 `{"error":"forbidden"}`；请求体 MUST 为不超过 64KB 的
UTF-8 JSON 对象且必填字段齐全，否则 400 `{"error":"invalid_body"}`。

#### Scenario: 令牌门与请求体校验

- **WHEN** 不带令牌、带错令牌 POST `/api/content/review`；带正确令牌发送坏 JSON、缺 `passed`、`passed="yes"`；
  对 `/api/content/board` 发 POST；对未知路径发 POST；对 `/api/content/review` 发 GET
- **THEN** 依次 403 `{"error":"forbidden"}`、403 `{"error":"forbidden"}`、400 `{"error":"invalid_body"}`、
  400 `{"error":"invalid_body"}`、400 `{"error":"invalid_body"}`、405 `{"error":"method_not_allowed"}`、
  404 `{"error":"not_found"}`、405 `{"error":"method_not_allowed"}`

## ADDED Requirements

### Requirement: 控制台周报读面与生成路由

控制台 SHALL 提供只读 `GET /api/content/reports?limit=`（缺省 10，1..100 整数，非法 400
`{"error":"invalid_limit"}`，返回 `list_weekly_reports` 形状）与写路由 `POST /api/content/reports/generate`
（令牌门；体可选 `anchor`、`weeks` 1..12 整数、`force` 布尔，类型非法 400 `{"error":"invalid_body"}`，非法
anchor/weeks 400 `{"error":"invalid_day"}`/`{"error":"invalid_weeks"}`，调 `generate_weekly_report(trigger="console")`
原样返回 JSON）。首页 MUST 含「周报」区块、`#report-generate`「生成周报」按钮、最新周报 Markdown 与历史列表，
随 `loadAll()` 刷新且零外链。

#### Scenario: 周报路由令牌门与生成幂等

- **WHEN** 起控制台（port=0）后 GET `/api/content/reports`（及 limit=0/101/abc/5.5）、无令牌 POST
  `/api/content/reports/generate`、带令牌发送非法 anchor / weeks=0 / weeks="4" / force="yes" / 非 JSON、
  合法 `{"anchor":"2026-12-30"}`、GET `/api/content/reports?limit=5`、同周 `{"anchor":"2026-12-31"}`、
  `{"anchor":"2026-12-31","force":true}`、GET `/api/content/reports`、POST `/api/content/reports`、
  GET `/api/content/reports/generate`
- **THEN** 初始 200 `{ok:true,version:1,total:0,count:0,latest:null,reports:[]}`；非法 limit 400 invalid_limit；
  无令牌 403 forbidden；非法参数分别 400 invalid_day / invalid_weeks / invalid_body；合法 POST 200 ok=true /
  not_due=false、trigger=console、week_start=2026-12-28 / week_end=2027-01-03、Markdown 含标题，且
  weekly_reports=1 其他表不变；GET 200 total=1 / latest.id 对应 / Markdown 一致；同周 POST 200 not_due=true /
  reason=already_generated、id 不变不增行；force POST 200 not_due=false 新 id、GET total=2 且 latest 为最新；
  GET 读面只读；POST 读路由与 GET 写路由均 405 method_not_allowed

#### Scenario: 首页周报区块

- **WHEN** GET `/`
- **THEN** 200 且 HTML 含「周报」「生成周报」、`report-generate`、`report-latest`、`report-history`、
  `/api/content/reports`、`/api/content/reports/generate`、`renderReports`、`loadReports`，且不含 `http://` / `https://`
