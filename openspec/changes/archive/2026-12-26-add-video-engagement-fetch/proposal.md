---
lane: deep
stories: [us-cvl-engagement-collect, us-cvl-metrics-snapshot]
---

# Proposal: add-video-engagement-fetch

## Why

用户 2026-12-25 拍板的《视频解决方案深度优化方案》§6 把「评论采集 + 数据采集」列进 P0；
`add-video-content-loop`（M1）已经交付了**归一化 + 落库 + 幂等 + 查询**的确定性半边
（`engagement_collect` / `engagement_list` / `metrics_collect` / `metrics_query` 四个工具），
但它只吃调用方传进来的 `raw`，全仓没有任何代码去**平台侧**把 `raw` 拿回来。于是：

1. **M1 的采集面没有入口**：评论与指标都要靠人或别的东西把平台 JSON 塞进 `raw` 参数；
   团队（M3）里的互动位 / 归因位拿不到自己的数据。
2. **登录态已经现成**：`fd-vaas-login`（:8766 扫码）已把小红书 / 抖音的 Playwright
   storage_state cookie 落在 `.agents/skills/fd-vaas-publish-videos/scripts/upstream/cookies/
   {xiaohongshu_uploader,douyin_uploader}/account.json`，分发面（publish）已经在用；抓取面
   没有理由再造一套登录。
3. **CI 不能有网、也不能有登录态**：真实抓取必须默认关闭（env 开关），且传输层可注入，
   让单测与故事探针用假 transport 走完整路径（M1 的约束「测试只吃 fixture JSON，不发网络请求」）。
4. **口径统一**：抓取工具拿到 raw 之后 MUST 走 M1 既有的归一化 + upsert 路径，不允许第二条
   写库路径——否则幂等、错误语义、表结构会分叉。

本 change 是 decision_program 的第 4 个里程碑（M4）：在 M1 的落库面之前加一段
**env-gated 的真实抓取**（小红书 + 抖音，评论 + 指标），默认关闭、可注入、复用 fd-vaas-login 登录态。
回复（M6）、剪辑环（M5）、审片闸、profile 均不在本 change。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/fetchers.py`**：
   - 常量：`FETCH_PLATFORMS = ("xiaohongshu", "douyin")`、`ENABLE_ENV = "VAAS_PLATFORM_FETCH"`、
     `COOKIE_DIR_ENV = "VAAS_COOKIE_DIR"`、`ACCOUNT_FILES`（平台 → 相对 cookie 根的文件名）。
   - `fetch_enabled(env=None)`：`VAAS_PLATFORM_FETCH` ∈ {1,true,on}（大小写不敏感）→ 开；默认关。
   - `account_file(platform, cookie_dir=None)` / `load_account(platform, cookie_dir=None)`：
     读 fd-vaas-login 的 `account.json`（Playwright storage_state），`cookies` 缺失或为空 →
     `FetchError("login_required")`。
   - `FetchError(code, message)`（`fetch_disabled` / `unknown_platform` / `login_required` /
     `missing_post_url` / `fetch_failed`）。
   - `get_transport()` / `set_transport(fn)`：模块级可注入 transport
     （签名 `transport(url, *, platform, kind, cookies, limit, cursor, timeout) -> dict`，
     `kind ∈ {"comments", "metrics"}`）；默认 transport 懒加载 patchright（缺包 → `fetch_failed`）。
   - `fetch_comments(platform, url, *, limit=20, cursor=None, transport=None, cookie_dir=None, enabled=None)`
     与 `fetch_metrics(platform, url, *, transport=None, cookie_dir=None, enabled=None)`：
     依次过门（平台 → 开关 → 登录态）→ 调 transport → 返回 `{ok: true, platform, raw, ...}` 或
     `{ok: false, error, message, ...}`（不抛异常）。
2. **本地 MCP 工具面 +2（`mcp-server/mcp_server/tools/content_loop.py`）**：
   - `engagement_fetch(content_item_id, platform, url=None, limit=20)`：取 content_item →
     解析 url（显式参数 → `distributions` 里该平台第一条 url → `missing_post_url`）→
     `fetch_comments` → 走 `engagement_collect` 同一归一化 + upsert 路径 → 返回
     `{ok, platform, url, seen, inserted, updated}`。
   - `metrics_fetch(content_item_id, platform, url=None)`：`fetch_metrics` → 走 `metrics_collect`
     同一路径（`source="fetch:<platform>"`）→ 返回 `{ok, snapshot_id, metrics, status}`。
   - 2 个工具仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 40 → 42）。
3. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED`、`mcp-server/tool-surface.json`
   的 `content-loop` 组加 2 个工具、`tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（40 → 42）。
4. **测试**：`tests/test_content_loop_fetchers.py`（开关 / 登录态 / transport 注入 / 失败语义）、
   `tests/test_content_loop_fetch_tools.py`（工具面 + 注册 + 端到端假 transport 落库）。
   无新依赖（stdlib + 既有 sqlite 层）；默认 transport 只在真调用时才 import patchright。
5. **故事探针**：`mcp-server/scripts/story_probe_engagement_fetch.py`（终端 implement 卡 1.3 承接
   `acceptance.yaml` 的 3 条场景证据 acc-cvl-engagement-4 / -5 / acc-cvl-metrics-4）。
6. **蓝图**：`caas-video-loop.yaml` v2 → v3；`us-cvl-engagement-collect` 新增 acc-cvl-engagement-4 / -5，
   `us-cvl-metrics-snapshot` 新增 acc-cvl-metrics-4，两故事 `links.changes` 追加 `add-video-engagement-fetch`。

## Capabilities

### New Capabilities

- `engagement-fetch`: 平台真实抓取（小红书 / 抖音）的 env-gated 门（开关 + fd-vaas-login 登录态）、
  可注入 transport、抓取原始 JSON 后走 M1 既有归一化 / upsert 路径（评论与指标各一条工具）。

### Modified Capabilities

- `unified-mcp-interface`: 本地 stdio 工具面从 40 个增至 42 个（+engagement_fetch / metrics_fetch），
  hosted 面保持 23 个不变；`tool-surface.json` 的 `content-loop`（internal）组加 2 个工具。

## Impact

- 改：`mcp-server/mcp_server/tools/content_loop.py`、`mcp-server/mcp_server/main.py`、
  `mcp-server/tool-surface.json`、`mcp-server/tests/test_hosted_surface.py`、
  `product-blueprints/caas-video-loop.yaml`（v3）
- 新：`mcp-server/mcp_server/content_loop/fetchers.py`、`mcp-server/tests/test_content_loop_fetchers.py`、
  `mcp-server/tests/test_content_loop_fetch_tools.py`、`mcp-server/scripts/story_probe_engagement_fetch.py`
- 依赖：**基于 `drive/add-video-content-attribution`（M2，607579a）的分支**，它叠在 M1
  `drive/add-video-content-loop`（127178e）上；M1 的 `content_items` / `comment_threads` /
  `metrics_snapshots` 表、`content_loop/{adapters,collect,store}.py` 与 `engagement_collect` /
  `metrics_collect` 的归一化 + 写库路径是本 change 的落点。M1/M2 未合入 main 前，本 change 的 base 是 M2 分支（stacked）。
- 不改：`content_loop/{state,store,adapters,collect,attribution}.py` 既有语义、`publish_*`、渲染面；
  hosted 工具面（仍 23 个）；`database.py` 表结构（不加表不加列）。
- 运行时副作用：默认 `VAAS_PLATFORM_FETCH` 未设 = 关，抓取工具只回 `fetch_disabled`，不读 cookie、不发请求。

## Non-Goals

- 不做回复 / 发送（M6 `add-video-reply-gate`）；抓取只读。
- 不做其余平台（视频号 / 快手 / B 站）；`FETCH_PLATFORMS` 只含 `xiaohongshu`、`douyin`。
- 不做账号画像（content_notes kind=profile）与归因（M2 已做 lessons）。
- 不做「抓取 → 归一化」以外的清洗 / 分页全量回溯：`limit` / `cursor` 原样传给 transport，由 transport 负责。
- 不新增表 / 列 / 迁移；不改 `engagement_collect` / `metrics_collect` 的返回契约。
- 不接线到 fleet 岗位 promptTemplate（M3 已落 fleet 包；岗位模板里对 `engagement_collect` /
  `metrics_collect` 的措辞不在本 change 改）。

## Stories

- `us-cvl-engagement-collect`（caas-video-loop v3，ready）：评论采集（只读）—— 新增
  acc-cvl-engagement-4（开关未开 / 无登录态 → 结构化错误、不发请求不写库）与
  acc-cvl-engagement-5（假 transport 注入 → 走 engagement_collect 同路径落库，重复抓取幂等）。
- `us-cvl-metrics-snapshot`（caas-video-loop v3，ready）：指标快照 —— 新增 acc-cvl-metrics-4
  （假 transport 注入 → metrics_snapshots 当天一行，source=fetch:<platform>；开关未开 → fetch_disabled 不写快照）。