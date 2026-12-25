## ADDED Requirements

### Requirement: 抓取熔断门与健康记账

`fetchers._fetch` MUST 在开关门与平台门之后、读 cookie 与调 transport 之前检查 `platform_health`：
平台处于 `paused` 时 MUST 直接返回
`{ok:false,error:"platform_paused",platform,reason,hint}` 且不调 transport。`login_required` 与
`fetch_failed` MUST 记为失败（连续失败 +1、达阈值熔断）；`ok=true` MUST 清零连续失败并解除熔断；
`fetch_disabled` / `unknown_platform` MUST 不记账。

#### Scenario: 熔断后抓取不触网

- **WHEN** 平台已 `paused` 后调用 `engagement_fetch`
- **THEN** 返回 `{ok:false,error:"platform_paused",platform:"xiaohongshu"}`，注入的 transport 未被调用

#### Scenario: 失败计数与成功清零

- **WHEN** `engagement_fetch` 因无 cookie 返回 `login_required` 两次后第三次成功
- **THEN** 两次失败后 `consecutive_failures=2`、`status=degraded`；成功后 `consecutive_failures=0`、`status=healthy`