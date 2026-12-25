# reply-send Specification

## Purpose
评论回复的真实平台发送适配器（小红书 / 抖音）：把 M6 回复闸审批通过的草稿经 fd-vaas-login 的
登录态用 headless 浏览器 DOM 自动化真的发出去，并拿回平台回复 id。默认关闭口在 M6 的审批闸与限流闸，
本能力只负责「过闸之后怎么发」。

## Requirements

### Requirement: 发送入口门序

`send_reply(platform, post_url, platform_comment_id, text, *, timeout=30, driver=None, cookie_dir=None)`
MUST 按序过门：platform 不在 `SUPPORTED_PLATFORMS = ("xiaohongshu","douyin")` → 抛
`ReplySendError("unsupported_platform")`（details 带 `available`）；`text` 去空白为空 → 抛
`ReplySendError("empty_text")`；`post_url` 为空 → 抛 `ReplySendError("missing_post_url")`；
否则 MUST 调 `fetchers.load_account(platform, cookie_dir)` 过登录态门（缺文件 / 坏 JSON / cookies 空 →
抛 `FetchError("login_required")`，details 带 `account_file`）。

#### Scenario: 不支持的平台

- **WHEN** `send_reply("kuaishou", "https://...", "c1", "hello")`
- **THEN** 抛 `ReplySendError`，`code == "unsupported_platform"`，`details["available"]` 含
  `xiaohongshu` 与 `douyin`，且不读 cookie、不调 driver

#### Scenario: 空正文与空作品链接

- **WHEN** `send_reply("xiaohongshu", "https://...", "c1", "   ")` 或 `post_url=""`
- **THEN** 分别抛 `ReplySendError`，`code == "empty_text"` / `"missing_post_url"`

#### Scenario: 无登录态

- **WHEN** `cookie_dir` 为空目录，调 `send_reply("xiaohongshu", url, "c1", "hi")`
- **THEN** 抛 `FetchError`，`code == "login_required"`，details 带 `account_file`，driver 不被调用

### Requirement: 可注入浏览器驱动

`reply_send` MUST 提供 `get_driver()` / `set_driver(fn)`（`fn=None` 复位默认浏览器驱动）；
driver 契约 MUST 为 `driver(platform, post_url, platform_comment_id, text, *, cookies, timeout) -> dict`。
`send_reply` MUST 优先用显式 `driver` 参数，其次 `get_driver()`，最后 `default_driver`；
driver 抛 `ReplySendError` MUST 透传；抛其他异常 MUST 包成
`ReplySendError("reply_failed")`；返回非 dict MUST 抛 `ReplySendError("reply_failed")`；
返回 dict MUST 补默认键 `sent=True`、`platform_reply_id=None` 后原样返回。

#### Scenario: 注入 driver 收到完整参数

- **WHEN** 写入 `xiaohongshu_uploader/account.json`（cookies 非空）并调
  `send_reply("xiaohongshu", url, "c1", " 你好 ", driver=fake)`
- **THEN** `fake` 收到 `platform="xiaohongshu"`、`post_url=url`、`platform_comment_id="c1"`、
  `text="你好"`、非空 `cookies`、`timeout=30`；返回 dict 保留 `platform_reply_id` 并补 `sent=True`

### Requirement: 评论定位

`send_reply_on_page` MUST 先等评论接口 JSON 到达（`PLATFORM_PROFILES[platform]["comment_api"]`
命中响应 url 子串，xhs `comment/page` / dy `comment/list`），按 `platform_comment_id` 在响应 JSON
（含嵌套 `sub_comments` / 任意层级 dict）里取目标评论正文；再遍历
`comment_item_selectors` 命中的评论节点：属性 `data-id` / `data-comment-id` / `id` / `data-cid`
等于 `platform_comment_id` 或节点 `inner_text` 含目标正文规范化片段（前 24 字）即命中。
超时找不到 MUST 抛 `ReplySendError("comment_not_found")`（details 带 `platform_comment_id` 与
`comment_nodes` 数）。

#### Scenario: 评论接口 JSON 映射 id→正文

- **WHEN** 对 xhs 评论接口形状 payload（含一级评论与 `sub_comments` 二级回复）调
  `extract_comment_entries(payload)` 与 `find_comment_text([payload], "c2")`
- **THEN** 能取到二级回复的 `(id, text)`，`find_comment_text` 返回其正文；未知 id 返回 `None`

#### Scenario: 页面找不到目标评论

- **WHEN** 评论接口响应里只有 `c100`，却以 `platform_comment_id="missing"` 调
  `send_reply_on_page`
- **THEN** 抛 `ReplySendError`，`code == "comment_not_found"`

### Requirement: 回复提交与回执

命中评论节点后，`send_reply_on_page` MUST 依次点「回复」→ 填正文 → 点「发送」，并用
`PLATFORM_PROFILES` 的选择器（`reply_button_selectors` / `input_selectors` / `send_button_selectors` 与
对应文本）定位可见元素；放完之后 MUST 等回复提交响应（`reply_api` 子串命中），用 `extract_reply_id`
取 `platform_reply_id`。点击失败、平台返回 `success: false`、超时无响应且输入框未清空 MUST 抛
`ReplySendError`；成功 MUST 返回含 `sent=True`、`via="browser-dom"`、`platform`、`platform_reply_id`、
`post_url`、`raw_reply_response` 的 dict。

#### Scenario: 本地 fixture 页完成回复（真实浏览器）

- **WHEN** 用 playwright + 本机 Chrome 打开 fixture 页（route 拦截 `comment/page` 返回含 `c100`
  正文的 JSON、`comment/post` 返回 `{"success": true, "data": {"comment": {"id": "r-900"}}}`），
  调 `send_reply_on_page(page, "xiaohongshu", "c100", "已私信你啦", timeout=10)`
- **THEN** 返回 `sent=True`、`platform_reply_id="r-900"`；fixture DOM 出现新回复节点 `.reply-item`
  且其文本为「已私信你啦」，输入框被清空

#### Scenario: 平台返回失败

- **WHEN** 同一 fixture 页但 `comment/post` 返回 `{"success": false}`
- **THEN** `send_reply_on_page` 抛 `ReplySendError`，`code == "send_failed"`

### Requirement: 默认 transport 接真实发送

`reply._default_transport(platform, post_url, platform_comment_id, text, *, timeout=30)` MUST 调
`reply_send.send_reply(...)` 并把 `ReplySendError` 映射成 `ReplyError(code, message, details)`；
`FetchError("login_required")` MUST 原样上抛（工具层走原有 `login_required` 审计分支）。
`reply_transport_unavailable` MUST 不再出现。

#### Scenario: 默认 transport 经 reply_send 发送成功

- **WHEN** `reply.set_transport(None)`、`reply_send.set_driver(fake)`（返回
  `{"platform_reply_id": "pr-default"}`）、`VAAS_COOKIE_DIR` 指向含 `xiaohongshu_uploader/account.json`
  的目录，对已审批草稿调 `engagement_reply(t1, message_id, approved_by="op")`
- **THEN** 返回 `ok=True`、`sent=True`、`platform_reply_id="pr-default"`，线程 `replied`，
  `reply_log` 有一条 `action="sent"`，草稿 `sent_at` 非空；fake 收到 `(platform, post_url, "c1", text)`

#### Scenario: 默认 transport 报 comment_not_found 时结构化失败

- **WHEN** 同上但 fake driver 抛 `ReplySendError("comment_not_found")`
- **THEN** 返回 `ok=False`、`error="comment_not_found"`，`reply_log` 有 `action="failed"` 行，
  线程仍 `pending_review`，草稿 `sent_at` 仍为 NULL
