## ADDED Requirements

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