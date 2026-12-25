# reply-gate (delta)

## MODIFIED Requirements

### Requirement: 默认 transport 的登录态门

默认 transport MUST 先经 fd-vaas-login 登录态（`fetchers.load_account(platform)`）：缺登录态 MUST 让
`engagement_reply` 返回 `{ok:false, error:"login_required", platform, account_file}` 并写
`reply_log(action="login_required")`（此时不启动浏览器、不发请求）；有登录态时 MUST 调
`reply_send.send_reply(platform, post_url, platform_comment_id, text, timeout=timeout)` 走真实平台
DOM 发送（小红书 / 抖音），`ReplySendError` MUST 映射为 `ReplyError(code, message, details)` 由工具层
转 `{ok:false, error: code}` 并写 `reply_log(action="failed")`，成功返回的 dict MUST 含
`platform_reply_id`（可为 None）；`reply_transport_unavailable` MUST 不再出现。

#### Scenario: 无登录态时被登录态门拦下

- **WHEN** 未注入 transport、`VAAS_COOKIE_DIR` 指向空目录，对已审批草稿调 `engagement_reply`
- **THEN** 返回 `ok=false`、`error="login_required"`，带 `platform` 与 `account_file`，草稿 `sent_at` 仍为 NULL

#### Scenario: 有登录态时走真实发送适配器

- **WHEN** 未注入 transport、`VAAS_COOKIE_DIR` 指向有 `xiaohongshu_uploader/account.json` 的目录、
  `reply_send.set_driver(fake)`（返回 `{"platform_reply_id": "pr-default"}`），对已审批草稿调
  `engagement_reply(t1, message_id=msg_id, approved_by="op")`
- **THEN** 返回 `ok=true`、`sent=true`、`platform_reply_id="pr-default"`、`thread_status="replied"`；
  草稿 `sent_at` 非空、`approved_by="op"`；`reply_log` 有一条 `action="sent"`