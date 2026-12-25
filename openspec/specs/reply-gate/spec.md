# reply-gate Specification

## Purpose
评论回复闸：回复默认先审后发（草稿进审核队列、待人确认才发），只有 reply-policy 白名单类别才允许自动，
spam / negative 永不自动回，高意向咨询可升级给人；发送前过静音时段与限流；全量写 `reply_log` 审计。

## Requirements

### Requirement: 回复策略加载

`load_policy(path=None)` MUST 按「显式 path → 环境变量 `VAAS_REPLY_POLICY` → 仓内默认
`scripts/policy/reply-policy.json` → 内置 `DEFAULT_POLICY`」取策略；缺键 MUST 用默认值补齐
（`always_review=true`、`auto_ok_categories=[]`、`never_reply_categories=["spam","negative"]`、
`lead_categories=["intent","consult"]`、`rate_limit.per_hour=10`、`quiet_hours=null`）。非法 JSON 或非 dict
MUST 抛 `ReplyError("invalid_policy")`。

#### Scenario: 策略文件只覆盖单个字段

- **WHEN** `VAAS_REPLY_POLICY` 指向 `{"rate_limit": {"per_hour": 3}}`
- **THEN** `load_policy()` 返回的 `rate_limit.per_hour == 3`，`always_review is True`、
  `auto_ok_categories == []`、`never_reply_categories == ["spam", "negative"]`

#### Scenario: 非法策略文件

- **WHEN** `VAAS_REPLY_POLICY` 指向一个非 JSON 文件
- **THEN** 抛 `ReplyError`，`code == "invalid_policy"`

### Requirement: 类别裁决

`category_action(policy, category)` MUST 返回三态之一：`never_reply`（类别 ∈ `never_reply_categories`，优先级最高）、
`auto_ok`（仅当 `always_review=false` 且类别 ∈ `auto_ok_categories`）、`review`（其余，含 category 为空）。

#### Scenario: 默认策略下 consult 走审核、spam 永不回

- **WHEN** 用默认策略调 `category_action(policy, "consult")` 与 `category_action(policy, "spam")`
- **THEN** 前者返回 `review`，后者返回 `never_reply`

#### Scenario: 白名单需同时关掉总闸才生效

- **WHEN** 策略为 `always_review=false` 且 `auto_ok_categories=["consult"]`，再分别以
  `always_review=true` 的同白名单策略调 `category_action(policy, "consult")`
- **THEN** 前者返回 `auto_ok`，后者返回 `review`；`spam` 即使在白名单里也仍返回 `never_reply`

### Requirement: 评论归类

`engagement_classify(thread_id, category, sentiment=None)` MUST 只接受
`CATEGORIES = ("consult","intent","correction","negative","spam","other")` 之一，否则返回
`{ok:false, error:"invalid_category", allowed}`；thread 不存在 MUST 返回 `{ok:false, error:"not_found"}`；
成功 MUST 写回 `comment_threads.category`（`sentiment` 给了就写）并返回 `{ok:true, thread_id, category, sentiment}`。

#### Scenario: 给评论打 consult / spam 标签

- **WHEN** 对两条采集回来的评论分别调 `engagement_classify(t1, "consult")` 与 `engagement_classify(t2, "spam")`
- **THEN** 均 `ok=true`，`engagement_list(category="consult")` 能查到 t1、`category="spam"` 能查到 t2；
  再调 `engagement_classify(t1, "bogus")` 返回 `invalid_category`

### Requirement: 回复草稿与审核队列

`engagement_draft(thread_id, text, drafted_by="agent")` MUST：thread 不存在 → `not_found`；`text` 去空白为空 →
`empty_text`；其余类别 MUST 写一条 `comment_messages(direction="out", text, drafted_by)`
（`approved_by`/`sent_at`/`result` 为 NULL）、把线程置 `pending_review`、写 `reply_log(action="drafted")`，
返回 `{ok:true, action:"queued_for_review", message_id, status:"pending_review", lead}`（`lead=true` 当类别 ∈
`lead_categories`）。草稿 MUST NOT 触发发送。

#### Scenario: 咨询类评论进审核队列

- **WHEN** 评论 t1 已归类 consult，策略 `auto_ok_categories=[]`，调 `engagement_draft(t1, "你好…")`
- **THEN** 返回 `action="queued_for_review"`、`status="pending_review"`、`message_id` 为整数、`lead=true`；
  `engagement_list(status="pending_review")` 恰含 t1；`comment_messages` 该条 `sent_at` 为 NULL

### Requirement: 永不回复类别

`engagement_draft` 对 `category_action == "never_reply"` 的线程 MUST：把线程置 `never_reply`、写
`reply_log(action="never_reply")`、MUST NOT 建 out 消息，返回 `{ok:true, action:"never_reply",
message_id:null, status:"never_reply"}`。

#### Scenario: spam 评论被标 never_reply

- **WHEN** 评论 t2 已归类 spam，调 `engagement_draft(t2, "感谢关注")`
- **THEN** 返回 `action="never_reply"`、`message_id=null`；`engagement_list(status="never_reply")` 恰含 t2；
  `comment_messages` 里没有 t2 的外发消息

### Requirement: 回复发送的审批与静音闸门

`engagement_reply(thread_id, message_id=None, approved_by=None, url=None, now=None)` MUST 按序先过审批与静音：
thread 不存在 → `not_found`；类别 never_reply → `never_reply`；无未发送的 out 草稿（`message_id` 指定或该线程最新一条）
→ `no_draft`；非 `auto_ok` 且 `approved_by` 为空 → `needs_approval` 并写 `reply_log(action="blocked_review")`；
命中 `quiet_hours`（按 `now` 自身时区钟点，跨午夜支持）→ `quiet_hours` 并写审计。未过闸前 MUST NOT 调 transport。

#### Scenario: 未审批的草稿不发送

- **WHEN** 对 t1 的草稿调 `engagement_reply(t1, message_id=msg_id)`（`approved_by` 为空）
- **THEN** 返回 `ok=false`、`error="needs_approval"`，transport 零调用，`comment_messages.sent_at` 仍为 NULL，
  `reply_log` 有一条 `action="blocked_review"` 的审计行

### Requirement: 回复限流

`engagement_reply` MUST 在发送前按 `rate_limit.per_hour` 限流：统计 `reply_log` 中 `action="sent"` 且
`created_at >= now-3600s` 的行数，`≥ per_hour` 时 MUST 返回
`{ok:false, error:"rate_limit", reason:"rate_limit", limit, sent_last_hour}`、写
`reply_log(action="rate_limited")`（detail 含 `reason="rate_limit"`），且 MUST NOT 调 transport、MUST NOT 改
`comment_messages` / `comment_threads`。

#### Scenario: 本小时已发满 10 条被限流且不发请求

- **WHEN** `rate_limit.per_hour=10` 且同一 `now` 下已有 10 条 `action="sent"` 的审计行，再对第 11 条草稿调
  `engagement_reply(..., approved_by="probe", now=同一时刻)`
- **THEN** 返回 `ok=false`、`error="rate_limit"`、`reason="rate_limit"`、`limit=10`、`sent_last_hour=10`，
  transport 调用次数不增，`reply_log` 新增一条 `action="rate_limited"`，该草稿 `sent_at` 仍为 NULL

### Requirement: 回复发送与回写

过闸后 `engagement_reply` MUST 解析分发 url（显式 `url` → 该 content_item 的 distributions 中同平台第一条 →
无则 `missing_post_url`）并调 transport；成功 MUST 回写 `comment_messages.sent_at/approved_by/result`、把线程置
`replied`、写 `reply_log(action="sent")`，返回 `{ok:true, sent:true, thread_id, message_id, thread_status:"replied",
platform_reply_id, result}`。

#### Scenario: 审批后发送成功

- **WHEN** 注入假 transport 后对已审批草稿调 `engagement_reply(t1, message_id=msg_id, approved_by="op")`
- **THEN** 返回 `ok=true`、`sent=true`、`thread_status="replied"`；fake 收到 `(platform, post_url,
  platform_comment_id, text)`；该草稿 `sent_at` 非 NULL、`approved_by="op"`；`reply_log` 有一条 `action="sent"`

### Requirement: 可注入 reply transport

系统 MUST 提供 `get_transport()` / `set_transport(fn)`（`fn=None` 复位默认），transport 契约 MUST 为
`transport(platform, post_url, platform_comment_id, text, *, timeout=30) -> dict`。transport 抛异常或返回非 dict
MUST 转 `{ok:false, error:"reply_failed"}`、写 `reply_log(action="failed")`，草稿 MUST NOT 标发送、线程保持
`pending_review`。

#### Scenario: transport 抛错时结构化失败

- **WHEN** 注入的 fake transport 抛 `RuntimeError("boom")`，对已审批草稿调 `engagement_reply`
- **THEN** 返回 `ok=false`、`error="reply_failed"`；`reply_log` 有 `action="failed"` 行；
  该草稿 `sent_at` 仍为 NULL、线程状态仍 `pending_review`

### Requirement: 默认 transport 的登录态门

默认 transport MUST 先经 fd-vaas-login 登录态（`fetchers.load_account(platform)`）：缺登录态 MUST 让
`engagement_reply` 返回 `{ok:false, error:"login_required", platform, account_file}` 并写
`reply_log(action="login_required")`（此时不启动浏览器）；有登录态时 MUST 调
`reply_send.send_reply` 走真实平台 DOM 发送，`ReplySendError` MUST 映射为 `ReplyError(code)` 由工具层转
`{ok:false, error: code}` 并写 `reply_log(action="failed")`；`reply_transport_unavailable` MUST 不再出现。

#### Scenario: 无登录态时被登录态门拦下

- **WHEN** 未注入 transport、`VAAS_COOKIE_DIR` 指向空目录，对已审批草稿调 `engagement_reply`
- **THEN** 返回 `ok=false`、`error="login_required"`，带 `platform` 与 `account_file`，草稿 `sent_at` 仍为 NULL

#### Scenario: 有登录态时走真实发送适配器

- **WHEN** 未注入 transport、`VAAS_COOKIE_DIR` 指向有 `xiaohongshu_uploader/account.json` 的目录、
  `reply_send.set_driver(fake)`（返回 `{"platform_reply_id": "pr-default"}`），对已审批草稿调
  `engagement_reply(t1, message_id=msg_id, approved_by="op")`
- **THEN** 返回 `ok=true`、`sent=true`、`platform_reply_id="pr-default"`、`thread_status="replied"`；
  草稿 `sent_at` 非空、`approved_by="op"`；`reply_log` 有一条 `action="sent"`

### Requirement: 回复处理记录

`engagement_record(thread_id, outcome, note=None)` MUST 只接受
`OUTCOMES = ("replied","ignored","escalated")`，非法 MUST 返回 `{ok:false, error:"invalid_outcome", allowed}`，
thread 不存在 MUST 返回 `not_found`；成功 MUST 把 `comment_threads.status` 置为 `outcome`、写
`reply_log(action="record")`，并把 `last_outcome`/`outcome_at`（给了 `note` 时还有 `note`）合并进
`content_items.engagement` JSON。

#### Scenario: 高意向咨询升级给人

- **WHEN** 对一条 consult 线程调 `engagement_record(thread_id, "escalated", note="高意向，需人工跟进")`
- **THEN** 返回 `ok=true`、`status="escalated"`，该线程状态为 `escalated`，`content_item_get` 的
  `engagement.last_outcome == "escalated"`

### Requirement: 回复发送熔断门与失败记账

`reply_send.send_reply` MUST 在参数门之后、读 cookie 与启动浏览器之前检查 `platform_health`：平台 `paused` 时
MUST 抛 `ReplySendError("platform_paused", ...)`（工具层返回 `{ok:false,error:"platform_paused"}` 并写 failed 审计），
不读 cookie、不调 driver。发送成功 MUST 清零连续失败并解除熔断；`login_required` / `reply_failed` /
`send_failed` / `comment_not_found` 等发送失败 MUST 记为失败并计入连续失败。

#### Scenario: 熔断后回复不启浏览器

- **WHEN** 平台已 `paused` 后调用 `engagement_reply`（已审批）
- **THEN** 工具返回 `{ok:false,error:"platform_paused"}`，注入的 driver 未被调用，`reply_log` 有 failed 审计

#### Scenario: 发送成功解除熔断

- **WHEN** 平台 `degraded` 时发送一次成功
- **THEN** `platform_health(platform)` 回到 `status=healthy`、`consecutive_failures=0`
