---
lane: deep
stories: [us-cvl-platform-health]
---

# Proposal: add-video-platform-adapters

## Why

第三方平台的登录态和页面/接口会频繁变化（cookie 过期按天、DOM / 接口改版按月）。现在
`content_loop/fetchers.py` 与 `content_loop/reply_send.py` 各自内嵌平台常量与选择器，且没有
主动发现机制：登录过期或平台改版，只能等人工跑任务时撞见 `login_required` / `comment_not_found` /
`send_failed` 才知道；同一平台连续失败后还会继续被调用、反复撞风控。

本 change 把第三方差异收进一份外置 profile，并补上「健康读面 + 干跑探针 + 连续失败熔断」：

- **适配器外置**：`scripts/policy/platform-adapters.json`（version / circuit / platforms：account_file、
  comment_api、metrics_api、reply_api、DOM 选择器、last_verified_at）；`VAAS_PLATFORM_ADAPTERS` 可覆盖；
  文件缺失或坏 JSON 回退内置默认并报 `ok=false` + error。fetchers 与 reply_send 都从这份 profile 读。
- **平台健康表**：`platform_health`（status / consecutive_failures / last_error / last_success_at /
  paused_at / paused_reason / last_probe_* / last_reset_*）；`record_success` / `record_failure` 落状态。
- **连续失败熔断**：阈值来自 profile `circuit.failure_threshold`（默认 3）。连续失败达到阈值 →
  `status=paused`；之后 `engagement_fetch` / `metrics_fetch` 与 `engagement_reply`（默认 transport）
  在进入网络/浏览器前直接返回 `platform_paused`（带 reason/hint），不再调 transport/driver；
  成功清零；`platform_health_reset` 或 `platform_health(probe=True)` 成功可解除。
- **干跑探针**：`platform_health(platform, probe=True)`：登录态门 → 打开作品页（给 url 或取该平台最新
  分发 url）→ 截评论接口 → 定位首条评论节点 / 回复按钮 / 回复输入框后停下（**不输入、不发送**）→
  写 `last_probe_*`；错误分类 `login_required` / `api_changed` / `dom_changed` / `probe_failed`。
- **cookie 过期检查**：读 account.json 的 cookies `expires`；过期 / 缺文件 / 24h 内到期在 board 标
  `needs_attention` + hint（如「去 fd-vaas-login 登录门户（localhost:8766）重新扫码」）。
- **读面**：新增 2 个本地 stdio 工具 `platform_health` / `platform_health_reset`（hosted 不注册，
  hosted 保持 23，stdio 55 → 57）；控制台新增 `/api/content/platforms` 与「平台健康」面板。

## Non-Goals

- 不做自动扫码登录（重登仍是 fd-vaas-login 登录门户里的人工扫码）；只做检测、提示与恢复。
- 不做平台改版的自动修复（DOM/接口变化仍需人改 profile JSON 对应段，改完跑探针验证）。
- 不新增其他平台（仍 xiaohongshu / douyin）。
- 不做定时调度器（探针由人/定时任务/巡检调用 `platform_health(probe=True)`；工具本身只读+干跑）。