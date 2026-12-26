## MODIFIED Requirements

### Requirement: 控制台管理动作路由与令牌门

控制台 HTTP 服务 MUST 提供 6 个 POST 写路由，复用既有核心函数与审计、不复制业务判定：
`/api/content/review`、`/api/content/reply/approve`、`/api/content/reply/record`、
`/api/content/platforms/reset`、`/api/content/platforms/probe`、`/api/content/sync`。写路由 MUST 校验请求头
`X-VAAS-Console-Token` 与 `server.console_token` 一致（常量时间比较），缺失、不符或令牌为空 → 403
`{"error":"forbidden"}`；请求体 MUST 为不超过 64KB 的 UTF-8 JSON 对象且必填字段齐全，否则 400
`{"error":"invalid_body"}`。

#### Scenario: 令牌门与请求体校验

- **WHEN** 不带令牌、带错令牌 POST `/api/content/review`；带正确令牌发送坏 JSON、缺 `passed`、`passed="yes"`；
  对 `/api/content/board` 发 POST；对未知路径发 POST；对 `/api/content/review` 发 GET
- **THEN** 依次 403 `{"error":"forbidden"}`、403 `{"error":"forbidden"}`、400 `{"error":"invalid_body"}`、
  400 `{"error":"invalid_body"}`、400 `{"error":"invalid_body"}`、405 `{"error":"method_not_allowed"}`、
  404 `{"error":"not_found"}`、405 `{"error":"method_not_allowed"}`

### Requirement: 控制台管理动作结果映射与页面模板

核心返回 `ok=false` 且 `error` 为 `not_found` / `unknown_platform` MUST 映射 404 + 原样 JSON；其余结果（含
业务拒绝 `invalid_status` / `issues_required` / `invalid_outcome` / `quiet_hours` 等）MUST 返回 200 + 原样
JSON。模板 MUST 含 `<meta name="vaas-console-token" content="__VAAS_CONSOLE_TOKEN__">`、提示区，以及「通过审片」
「打回」「批准发送」「忽略」「升级」「干跑探针」「解除熔断」「采集全部」按钮、动作文案与 6 条写路由路径；
`GET /` MUST 注入会话令牌且不残留占位符；模板 MUST NOT 含 `http://` / `https://` 外链；控制台 MUST NOT 提供 CORS 头。

#### Scenario: 审片动作（打回 / 通过 / 未知 / 重复）

- **WHEN** 对 produced 条目 `i-pro` 先 POST `{"item":"i-pro","passed":false,"issues":["字幕错字"],"reviewer":"operator"}`，
  再 POST `{"item":"pro-slug","passed":true,"reviewer":"operator","checks":{四查全 true}}`；再对未知 id 与已
  reviewed 条目 POST `passed=true`
- **THEN** 打回 200 `ok=true`、`status=="produced"` 且 `review.issues==["字幕错字"]` 落库；通过 200 `ok=true`、
  `status=="reviewed"`，`content_item_view` 返回 `item.status=="reviewed"`、`review.reviewer=="operator"`；
  未知 id 404 且 `error=="not_found"`；重复通过 200 `ok=false`、`error=="invalid_status"`

#### Scenario: 回复审批与记录动作

- **WHEN** 注入返回 `{"platform_reply_id":"r-900"}` 的假 transport 后 POST `/api/content/reply/approve`
  `{"thread_id":"t-1","approved_by":"operator"}`；再 POST `/api/content/reply/record` 对 t-2
  `outcome="ignored"`、对 t-1 `outcome="bogus"`、对未知线程；再缺令牌 POST approve
- **THEN** 批准 200 `ok=true`、`sent=true`、`thread_status=="replied"`、`platform_reply_id=="r-900"`，transport
  收到 `("xiaohongshu", distribution url, "c1", 草稿正文)`，`comment_threads.status=="replied"`、
  `comment_messages.sent_at` 非空且 `approved_by=="operator"`、`reply_log` 有 1 条 `action=="sent"`；record
  ignored 200 `ok=true` 且线程 `status=="ignored"`；非法 outcome 200 `ok=false`、`error=="invalid_outcome"`；
  未知线程 404 且 `error=="not_found"`；缺令牌 403

#### Scenario: 平台复位与干跑探针动作

- **WHEN** xiaohongshu 连续失败 3 次为 paused、cookie 文件有效且注入成功假探针 driver 后，POST
  `/api/content/platforms/reset` `{"platform":"xiaohongshu","by":"operator"}` 与 POST
  `/api/content/platforms/probe` `{"platform":"xiaohongshu","url":"..."}`；再对未知平台 weibo 调 reset / probe
- **THEN** reset 200 `ok=true`、`status=="healthy"`、`consecutive_failures==0`、`last_reset_by=="operator"`；
  probe 200 `ok=true`、`probe.steps.reply_input=="ok"`、`probe.comments_seen==2`，`platform_health` 状态
  `last_probe_result.ok==true` 且 `status=="healthy"`；未知平台 reset/probe 均 404 且
  `error=="unknown_platform"`

## ADDED Requirements

### Requirement: 控制台「采集全部」动作路由

`POST /api/content/sync` MUST 走本地工具 `content_sync`：请求体可选 `item`（非空字符串，id 或 slug）、
`platform`（非空字符串）、`limit`（1..100 整数，缺省 20）、`comments` / `metrics`（布尔，缺省 true，
至少一个 true）；类型或范围非法 → 400 `{"error":"invalid_body"}`；未知 item → 404 `not_found`；未知平台
→ 404 `unknown_platform`；`fetch_disabled` 为业务拒绝 → 200 原样返回 `ok=false`。首页模板 MUST 含
`#sync-all`「采集全部」按钮与 `/api/content/sync`，成功后提示「采集完成 · 成功 X/Y」并刷新读面。

#### Scenario: 同步路由令牌门与过滤参数

- **WHEN** 不带令牌 POST `/api/content/sync`；带令牌发送 `{"limit":true}`、`{"comments":false,"metrics":false}`、
  `{"item":"no-such"}`、`{"platform":"weibo"}`；再发送 `{"platform":"xiaohongshu","limit":5,"comments":true,"metrics":false}`
  与 `{"item":"<slug>"}`
- **THEN** 依次 403 `{"error":"forbidden"}`、400 `invalid_body`、400 `invalid_body`、404 `not_found`、404
  `unknown_platform`；过滤调用 200 `ok=true` 且只含小红书目标、`totals.metrics=="skipped"`；按 slug 过滤 200
  且只含该内容目标

#### Scenario: 抓取关闭与页面入口

- **WHEN** 关闭抓取开关后带令牌 POST `/api/content/sync`；GET `/`
- **THEN** 返回 200、`ok=false`、`error=="fetch_disabled"`；`/` HTML 含 `采集全部` 与 `/api/content/sync`
  且不含 `http://` / `https://` 外链