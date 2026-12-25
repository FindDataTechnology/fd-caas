# platform-adapters Specification

## Purpose
第三方平台（小红书 / 抖音）的差异治理：把接口匹配串与回复 DOM 选择器外置成可改的 profile，
提供平台健康读面（登录态 cookie 过期检查、连续失败熔断、干跑探针）与失败分类，让登录态与页面
频繁变化时有预警、有止损、有验证手段，不用等人工跑任务撞错。

## Requirements

### Requirement: 适配器 profile 外置与回退

平台差异 MUST 收进 `scripts/policy/platform-adapters.json`（`version` / `circuit.failure_threshold` /
`platforms.{xiaohongshu,douyin}`：`account_file`、`comment_api`、`metrics_api`、`reply_api` 与回复 DOM
选择器、`last_verified_at`）。`VAAS_PLATFORM_ADAPTERS` MUST 可指向替代文件。文件缺失、坏 JSON 或缺必填字段时
loader MUST 回退内置默认并返回 `ok=false` 与 `error`，不得抛异常。

#### Scenario: 默认 profile 可加载

- **WHEN** 调用 `platform_adapters.load_config()`
- **THEN** `ok=true`、`version>=1`、`platforms` 恰含 `xiaohongshu` 与 `douyin`，各含 `account_file`、
  `comment_api`、`metrics_api`、`reply_api`、`comment_item_selectors`、`reply_button_selectors`、`input_selectors`

#### Scenario: 环境变量覆盖与坏配置回退

- **WHEN** `VAAS_PLATFORM_ADAPTERS` 指向改过 `version` 的临时 JSON / 指向坏 JSON
- **THEN** 前者读回新 `version` 且 `ok=true`；后者回退内置默认（仍含两平台），`ok=false` 且 `error` 非空

### Requirement: 抓取与回复共用同一份 profile

`fetchers` 的账号文件、评论/指标接口匹配串与 `reply_send` 的 `PLATFORM_PROFILES` MUST 从同一份 profile
派生（不再各自内嵌常量）。修改 profile JSON 对应段 MUST 改变抓取匹配与回复选择器行为，无需改代码。

#### Scenario: 改 profile 即改行为

- **WHEN** 以覆盖 profile 把 `xiaohongshu.comment_api` 改成新串后调用 `fetchers` 与 `reply_send`
- **THEN** 抓取只匹配新串；`reply_send` 使用覆盖后的选择器（测试通过重载/覆盖验证）

### Requirement: 平台健康表与连续失败熔断

系统 SHALL 新增 `platform_health` 表（`platform` 主键、`status`、`consecutive_failures`、`last_error`、
`last_success_at`、`paused_at`、`paused_reason`、`last_probe_at`、`last_probe_result`、`last_reset_by`、
`last_reset_at`、`updated_at`）。连续失败达到 `circuit.failure_threshold`（默认 3）MUST 置 `status=paused`；
之后抓取/回复 MUST 在调 transport/driver 前返回 `platform_paused`；成功清零。

#### Scenario: 连续失败达阈值熔断并解除

- **WHEN** 同平台连续 3 次 `login_required`/`fetch_failed` 失败，再调 `engagement_fetch`
- **THEN** `platform_health(platform)` 为 `status=paused`、`consecutive_failures=3`；抓取返回
  `{ok:false,error:"platform_paused"}` 且不调 transport；`platform_health_reset` 后恢复 `healthy` 并可再抓

### Requirement: 干跑探针

`platform_health(platform, probe=True)` MUST 先过登录态门（缺/坏 account.json → `login_required` 并记失败），
再打开作品页（`url` 或该平台最新分发 url；无 url → `missing_post_url` 不计失败），截评论接口并定位首条评论节点、
回复按钮、回复输入框后停下（**不输入、不发送**），结果写 `last_probe_at` / `last_probe_result`。失败 MUST 分类为
`login_required` / `api_changed` / `dom_changed` / `probe_failed` 并计入连续失败。

#### Scenario: 探针成功与分类失败

- **WHEN** 注入假 probe driver 成功 / 报 `dom_changed` / 无 cookie
- **THEN** 成功返回 `ok=true` 且 `probe.steps` 全 `ok`、连续失败清零；`dom_changed` 返回 `error=dom_changed`
  并 +1 失败；无 cookie 返回 `error=login_required` 并 +1 失败

### Requirement: cookie 过期检查与健康读面

`cookie_status(platform)` MUST 读 account.json cookies 的 `expires` 返回 `present`、`ok`、`cookies_count`、
`expires_at`（最晚正 expiry）、`expired`、`expires_known`；缺文件/空 cookies → `ok=false` 且 hint 指向
fd-vaas-login 登录门户。`platform_health()` MUST 返回 `{ok:true, adapter:{version,source,ok,error},
platforms:[...], counts:{total,healthy,degraded,paused,attention}}`；每平台含 `label`、`cookie`、`circuit`、
`needs_attention`、`hint`。

#### Scenario: 缺 cookie 与正常 cookie

- **WHEN** cookie 目录缺失 / 写入带未来 expiry 的 account.json
- **THEN** 前者该平台 `cookie.ok=false`、`needs_attention=true` 且 hint 含 `fd-vaas-login`；后者
  `cookie.ok=true`、`expired=false`、`expires_known=true`、`needs_attention=false`
