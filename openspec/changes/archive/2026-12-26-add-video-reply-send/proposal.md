---
lane: deep
stories: [us-cvl-reply-send]
---

# Proposal: add-video-reply-send

## Why

M6 `add-video-reply-gate` 把「评论怎么回」的闸门做全了（归类 → 草稿 → 审批 → 静音时段 → 限流 →
全量 `reply_log` 审计），但默认 transport 在登录态门之后直接抛 `reply_transport_unavailable`：
「v0 未接入真实平台发送（fd-vaas-engage 适配器后续接入）」。结果是回复队列能审、能限流、能审计，
**最后一步「真的发到平台」是空的**——评论互动闭环仍然只审不发。

本 change 把默认 transport 接成真实平台 DOM 发送（小红书 / 抖音），让「审批通过的草稿 → 真发出去 →
拿回平台回复 id → 线程置 replied」这条链路端到端成立；登录态门、审批闸、限流与审计口径全部沿用 M6，
不改回复策略，不引入新工具。

## What Changes

- 新增 `mcp-server/mcp_server/content_loop/reply_send.py`：
  - `send_reply(platform, post_url, platform_comment_id, text, *, timeout=30, driver=None, cookie_dir=None)`
    ——真实回复发送入口：平台门（`xiaohongshu` / `douyin`）→ 正文门 → 作品 url 门 →
    登录态门（复用 `fetchers.load_account`，缺登录态抛 `FetchError("login_required")`）→ 浏览器 DOM 驱动。
  - 浏览器 DOM 流程：headless Chromium（优先 patchright，回退 playwright；再回退 `channel="chrome"`）
    带 cookies 打开作品页 → 截评论接口 JSON（xhs `comment/page` / dy `comment/list`）→
    按 `platform_comment_id` 取到目标评论正文 → 定位评论节点（`data-id` 等属性或正文片段）→
    点「回复」→ 填正文 → 点「发送」→ 截回复提交响应（xhs `comment/post` / dy `comment/publish`）
    拿 `platform_reply_id`；找不到评论 / 输入框 / 发送按钮 / 平台报错 → 结构化 `ReplySendError`。
  - 驱动可注入：`get_driver()` / `set_driver(fn)`（测试/探针不发网络）；平台选择器集中在
    `PLATFORM_PROFILES`，平台改版只改配置。
- `content_loop/reply.py`：`_default_transport` 改为调 `reply_send.send_reply`，把
  `ReplySendError` 映射为 `ReplyError`（工具层落 `reply_log(action="failed")`，返回 `ok:false`）；
  `login_required` 仍由 `fetchers.load_account` 抛 `FetchError` 走原有审计分支。
- 不改 `engagement_reply` 的闸门顺序与返回结构；不改 reply-policy；不新增 MCP 工具与表。
- 测试：`test_content_loop_reply_send.py`（平台/正文/登录态/错误映射/JSON 解析 + 本地 fixture 页的
  真实浏览器 DOM 流程）、`test_content_loop_reply_tools.py` 增默认 transport 走 reply_send 的用例、
  `story_probe_reply_send.py` 两条故事场景（`acc-cvl-reply-send-1/2`）。
- 蓝图 `caas-video-loop.yaml` v12：新增 ready 故事 `us-cvl-reply-send` 并挂本 change。

## Non-Goals

- 不做微博 / B站 / 视频号等其他平台的评论回复（与 M4 抓取同口径：先小红书 + 抖音）。
- 不做二级回复的二级楼中楼层级定位、不做表情/图片回复、不做删评与私信。
- 不接验证码/滑块等风控处理；平台要求二次验证时由登录态与报错暴露给人处理。
- 不改回复策略默认值（仍 `always_review=true`、`auto_ok_categories=[]`、spam/negative 永不回）。