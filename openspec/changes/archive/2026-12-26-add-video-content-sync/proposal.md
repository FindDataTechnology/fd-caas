---
lane: deep
stories: [us-cvl-content-sync]
---

# Proposal: add-video-content-sync

## Why

M4 的 `engagement_fetch` / `metrics_fetch` 只能**单条内容 + 单个平台**手填调用；内容发布后，
运营/互动/归因岗位要自己记清「哪条内容、哪个平台、哪个 url」再逐个调用：

- 每天真正发出去的内容有几条、每条分发到 1~2 个平台，逐条点名采集既慢又容易漏；控制台「采集全部」按钮更无从接起。
- 缺少批量层面的**失败隔离**与**平台短路**：一条分发抓取失败不该中断整批；cookie 失效（`login_required`）
  或平台熔断（`platform_paused`）后，同平台剩余 URL 不该再重复触网。
- 评论与指标落库本来就是幂等的（`collect_comments` 按 platform + comment_id、`collect_metrics` 同日覆盖），
  需要一层薄编排把这些能力串成「已发布内容同步」的日常动作。

本 change 新增 `content_loop/sync.py` 与本地工具 `content_sync`，并在控制台加
`POST /api/content/sync` 与头部「采集全部」按钮：一次枚举 published / engaging / analyzed / learned 内容的
带 url 分发，按需抓评论与指标并落库。

## What Changes

- `content_loop/sync.py`：`sync_published()` 枚举已发布家族内容的分发目标（url 非空、按 item+platform+url
  去重），复用 `fetchers.fetch_comments` / `fetchers.fetch_metrics` + `collect.collect_comments` /
  `collect.collect_metrics`；参数校验（limit 1..100、comments/metrics 至少开一个）、unknown_platform /
  not_found 前置返回、抓取开关关闭 → `fetch_disabled`；单条失败不中断；`login_required` / `platform_paused`
  后同平台剩余目标与同目标剩余 kind 标 `skipped`；返回 `targets / succeeded / failed / skipped /
  skipped_platforms / totals / results`。
- 工具面：新增本地 stdio 工具 `content_sync`（hosted 不注册）；`mcp-server/tool-surface.json` 登记；
  本地 stdio 工具面 57 → 58，hosted 保持 23。
- 控制台：新增 `POST /api/content/sync`（进 `WRITE_ROUTES`，令牌门同现有写路由；请求体可选
  `item / platform / limit / comments / metrics`，非法 400）；首页头部加「采集全部」按钮，结果提示
  「采集完成 · 成功 X/Y（失败 N / 跳过 M）」并刷新读面。
- 单测、故事探针 `story_probe_content_sync.py`（3 场景）、蓝图 v15 新增 `us-cvl-content-sync`。

## Non-Goals

- 不新增定时调度器 / daemon：批量同步是被日节奏岗位或控制台按钮触发的同步动作，调度仍由外部 fleet 日节奏负责。
- 不改变既有单条 `engagement_fetch` / `metrics_fetch` 行为与返回口径。
- 不新增表、不改 schema；不复制适配器/归一化/闸口逻辑。
- 不绕过 `VAAS_PLATFORM_FETCH` 开关：默认关闭仍返回 `fetch_disabled`。