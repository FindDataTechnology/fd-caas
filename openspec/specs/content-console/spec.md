# content-console Specification

## Purpose
视频内容窗口：台账驱动的本地视频内容控制台——`content_board` 列表读面、`content_item_view` 详情读面（成片媒体 /
审片 / 分发 / 评论 / 指标互动率 / lessons / 时间线）、单页 HTML 窗口与本地 HTTP 服务（`/api/content/*` 与
`/media` 静态托管；读面只读 + 本地会话令牌门的 5 个 POST 管理动作：审片通过/打回、回复批准发送/记录、平台解除
熔断/干跑探针）。零新表、零新依赖；复用 M8 `build_inbox` / M9 `build_timeline` / M11 `weekly_review` 与回复
闸/平台健康核心函数，不新增 MCP 工具。

## Requirements

### Requirement: 台账列表读面

`console.content_board(status=None, q=None, limit=50)` MUST 返回 `{version, generated_at, items, total,
counts_by_status, available}`：`items` 按 `updated_at DESC, id ASC`，每行含 `id` / `slug` / `title` / `status` /
`status_label` / `campaign` / `platforms` / `pending` / `updated_at`；`status` 精确过滤，`q` 对 `title` / `slug`
不区分大小写子串匹配，`limit` 只截 `items` 不改 `total`；空库或表缺失 → `items == []`、`total == 0`、
`counts_by_status` 全 0、`available == False`；非法 `limit` MUST 抛 `ValueError("invalid_limit")`。

#### Scenario: 空库与缺表不抛错

- **WHEN** 在空库（`init_schema` 已跑过）与一个没有 `content_items` 表的裸库上调 `content_board()`
- **THEN** 两者均返回 `items == []`、`total == 0`、`available == False`、`counts_by_status` 覆盖 10 个状态且全 0

#### Scenario: 排序、过滤与截断

- **WHEN** 库里有 idea / produced / published 三条，调 `content_board()`、`content_board(status="produced")`、
  `content_board(q="<标题片段>")`、`content_board(limit=2)`
- **THEN** 无参时三条按 `updated_at` 降序且 produced 行 `pending == "review"`、`status_label == "成片待审"`；
  `status="produced"` → `total == 1`；`q` 命中 title 或 slug 且大小写不敏感；`limit=2` → `len(items) == 2` 且
  `total == 3`；`counts_by_status` 始终为全台账计数

#### Scenario: 非法 limit 与未知状态

- **WHEN** 调 `content_board(limit=0)` 与 `content_board(status="unknown_status")`
- **THEN** 前者抛 `ValueError("invalid_limit")`；后者返回 `items == []`、`total == 0`，不抛错

### Requirement: 内容详情读面

`content_item_view(item_id_or_slug)` MUST 返回 `{version, item, review, distributions, clips, comments, metrics,
lessons, timeline}`：`item` 来自 M1 `store.get_item`；`clips` 读 `assets` 同 slug 的成片并给出 `media_url`
（仅 `downloads` 根内）与 `playable`；`metrics` 每平台取 `fetched_at` 最新快照；`timeline` 复用 M9
`build_timeline`；未知 id MUST 抛 `ValueError("not_found")`。

#### Scenario: 已发布内容的完整详情

- **WHEN** 对一条 published 的 content_item（2 条评论线程、1 条 ok 快照 views=1000/likes=100/comments=20/
  collects=30/shares=10、1 条 lesson、1 行 type=video 成片 `downloads/video/<slug>/<slug>.mp4`）分别以 id 与 slug
  调 `content_item_view`
- **THEN** 两次结果相同；`clips[0].media_url == "/media/video/<slug>/<slug>.mp4"` 且 `playable == True`；
  `comments.threads == 2`；`metrics.xiaohongshu.engagement_rate == 0.16`；`lessons[0].observation` 有值；
  `timeline.events[0].type == "created"`

#### Scenario: 空链与不存在的 id

- **WHEN** 对一条停在 `idea` 的 content_item 与一个不存在的 id 调 `content_item_view`
- **THEN** 前者 `clips == []`、`distributions == []`、`metrics == {}`、`lessons == []`、`comments` 全 0、
  `timeline.events` 只有 1 条 `created`，不抛错；后者抛 `ValueError("not_found")`

#### Scenario: 非 ok 快照与根外成片

- **WHEN** 最新快照 `payload.status != "ok"`，或成片 `file_path` 指向 `downloads` 根之外
- **THEN** 该平台 `metrics[k].metrics is None` 且 `engagement_rate is None`；该 clip `media_url is None` 且
  `playable == False`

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

### Requirement: 单页窗口离线可用

`templates/console/index.html` MUST 是内联 CSS/JS 的单页 HTML：含「视频内容控制台」标题、`<video` 播放器、
闸口待办与本周复盘区块；MUST NOT 含 `http://` 或 `https://` 外链；`pyproject.toml` 的 package-data MUST 声明
`templates/console/*.html`。

#### Scenario: 页面存在且零外链

- **WHEN** 读模板文件与 `mcp-server/pyproject.toml`
- **THEN** 模板含「视频内容控制台」「<video」「闸口待办」「本周复盘」，不含 `http://` 与 `https://`；pyproject
  文本含 `templates/console/*.html`

### Requirement: 成片媒体托管与路径边界

`/media/<relpath>` MUST 只托管 `downloads_root` 真实路径内的普通文件：合法文件 200 返回整文件字节，
`Content-Type` 为 `video/mp4`（mp4），`Content-Length` 等于字节数；解码后含 `..` 段或 realpath 越界 MUST 403
`{"error":"forbidden"}`；不存在 MUST 404 `{"error":"not_found"}`。

#### Scenario: 合法成片 200

- **WHEN** GET `clips[0].media_url`（`<downloads_root>/video/<slug>/<slug>.mp4`）
- **THEN** 200、`Content-Type == "video/mp4"`、`Content-Length == len(bytes)`、body 与文件字节逐字节相等

#### Scenario: 越界与缺失

- **WHEN** 以原始请求行 GET `/media/video/../secret.txt`、`/media/video/%2e%2e/secret.txt`、
  `/media/video/nope/nope.mp4`
- **THEN** 前两者 403 且响应不含 secret 内容；最后一条 404 `{"error":"not_found"}`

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

### Requirement: 控制台指标体检读面

控制台 HTTP 服务 SHALL 提供只读路由 `GET /api/content/scorecard?anchor=`，返回
`metrics.build_scorecard(anchor)` 的 JSON；非法 anchor MUST 返回 400 `{"error":"invalid_day"}`；
对该路径发 POST MUST 返回 405 `{"error":"method_not_allowed"}`。路由 MUST 纳入只读路由集合且不写任何表。
首页模板 MUST 含「指标体系体检」区块与 `/api/content/scorecard`，展示周窗口、24 项统计、状态计数 chips、
「需要关注」告警列表（无告警时显示「无告警」）以及产出/质量/效果/闭环四层指标卡片（名称、归属/单位/阈值策略、
当前值、状态 chip，效果层附各平台值与状态），并随 `loadAll()` 刷新；模板 MUST 保持零外链。

#### Scenario: 指标体检路由与首页区块

- **WHEN** 起控制台（port=0）后 GET `/`、GET `/api/content/scorecard?anchor=2026-12-30`、
  GET `/api/content/scorecard?anchor=bad-day`、POST `/api/content/scorecard`
- **THEN** 首页 200 且含「指标体系体检」「需要关注」「scorecard-layers」与 `/api/content/scorecard`，
  且不含 `http://` / `https://` 外链；接口 200 返回 24 指标四层顺序 `output/quality/effect/loop` 与周窗口
  `2026-12-28 ~ 2027-01-03`，`counts` 与模块一致；非法 anchor 400 `{"error":"invalid_day"}`；
  POST 405 `{"error":"method_not_allowed"}`；请求前后各表行数不变

### Requirement: 控制台多周趋势与周次切换

控制台 HTTP 服务 SHALL 提供只读 `GET /api/content/trend?weeks=&anchor=`，返回 `metrics.build_trend(weeks, anchor)`
（含 `series`）；weeks 缺省 4，非整数或越界 MUST 返回 400 `{"error":"invalid_weeks"}`；anchor 非法 MUST 返回
400 `{"error":"invalid_day"}`；POST MUST 返回 405 `{"error":"method_not_allowed"}`。首页 MUST 含「多周指标趋势」
区块、周次切换控件 `#week-anchor` 与「回到本周」，weekly / scorecard / trend 共用 anchor，模板保持零外链。

#### Scenario: 趋势路由与首页区块

- **WHEN** 起控制台（port=0）后 GET `/`、GET `/api/content/trend?weeks=2&anchor=2026-12-16`、
  GET `/api/content/trend?anchor=bad-day`、GET `/api/content/trend?weeks=0|13|abc`、POST `/api/content/trend`
- **THEN** 首页 200 且含「多周指标趋势」「切换周次」「回到本周」「需关注告警」与 `/api/content/trend`；
  接口 200 与模块 `build_trend` 口径一致；非法参数分别 400 `invalid_day` / `invalid_weeks`；
  POST 405 `method_not_allowed`；请求前后各表行数不变

### Requirement: 控制台趋势可视化

首页「多周指标趋势」MUST 新增平台互动率折线图（Canvas `#trend-chart-rate`，每平台实线互动率 + 同色虚线
基线）、每周需关注告警数柱状图（Canvas `#trend-chart-alerts`）与「平台维度对比」表（`#trend-platform-table`，
列：平台 / 最新周互动率 / 上周 / 环比变化 / 基线 / 最新状态 / 告警周 / 告警数 / 最佳·最差周），数据取自
`series`，空数据显示空态，模板 MUST 零外链。

#### Scenario: 趋势折线图与平台对比表

- **WHEN** 起控制台读 `GET /` 与 `GET /api/content/trend?weeks=2&anchor=2026-12-16`、`weeks=1`
- **THEN** 首页 200 且含「平台互动率折线图」「每周需关注告警数」「平台维度对比」、`trend-chart-rate` /
  `trend-chart-alerts` / `trend-platform-table` / `trend-platform-rows` / `drawRateChart` / `drawAlertsChart` /
  `renderTrendPlatforms` / `getContext("2d")` 且不含 `http://` / `https://`；接口 `series` 与 `build_trend`
  一致（双平台、xiaohongshu latest=0.11 / delta=-0.05 / alerts_total=3），单周 delta 为 `null`；读请求前后各表行数不变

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
