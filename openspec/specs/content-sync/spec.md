# content-sync Specification

## Purpose
把已发布内容（`published` / `engaging` / `analyzed` / `learned`）在分发表里的 url 批量同步成评论与
指标快照：一次调用枚举全部带 url 分发，复用既有 fetcher 与 collect 幂等落库，单条失败隔离、
平台级登录失效/熔断自动短路，供岗位日节奏与控制台「采集全部」按钮使用。

## Requirements

### Requirement: 已发布内容批量同步目标与前置校验

`content_sync(content_item_id=None, platform=None, limit=20, comments=True, metrics=True)` SHALL 枚举
status 属于 `published/engaging/analyzed/learned` 的 content_item 经 slug 关联的 distribution 记录（url 非空、
按内容+平台+url 去重）作为同步目标。`limit` MUST 为 1..100 整数且 `comments` / `metrics` 至少一个为真，
否则返回 `ok=false`（`invalid_limit` / `invalid_kinds` / `no_kinds` / `invalid_platform`）。`platform`
未知 → `unknown_platform`；`content_item_id`（id 或 slug）查不到 → `not_found`；抓取开关关闭 →
`fetch_disabled`。前置失败 MUST NOT 触网或写库。

#### Scenario: 开关关闭与参数校验

- **WHEN** 抓取开关关闭时调 `content_sync()`；开关开启后调 `content_sync(platform="kuaishou")`、
  `content_sync(content_item_id="no-such")`、`content_sync(limit=0)`、`content_sync(limit=101)`、
  `content_sync(comments=False, metrics=False)`、`content_sync(platform=123)`
- **THEN** 依次返回 `fetch_disabled`、`unknown_platform`（带 available）、`not_found`、`invalid_limit`、
  `invalid_limit`、`no_kinds`、`invalid_platform`，且 transport 零调用、`comment_threads` /
  `metrics_snapshots` 零新增

### Requirement: 复用采集与幂等落库

每个目标 MUST 复用既有 `fetchers.fetch_comments` → `collect.collect_comments` 与
`fetchers.fetch_metrics` → `collect.collect_metrics`（`source="fetch:<platform>"`）落库；评论 `limit`
透传抓取，metrics 每目标只抓一次。重复执行 MUST 幂等：同 payload 评论不新增行、同日指标覆盖不新增行。
`comments` / `metrics` 为 false 时 MUST NOT 调用对应抓取。返回 MUST 含 `ok`、`targets`、`succeeded`、
`failed`、`skipped`、`skipped_platforms`、`totals`、`results`，且 `targets == succeeded + failed +
skipped`；顶层 `ok=true` 仅表示批次完成。

#### Scenario: 批量同步、幂等与过滤

- **WHEN** 两条 published 内容各有一条带 url 分发（小红书 + 抖音），调 `content_sync()` 后再调一次；
  再调 `content_sync(content_item_id=slug, comments=False)`、`content_sync(platform="xiaohongshu")`、
  `content_sync(limit=1)`
- **THEN** 首次 `ok=true`、`targets=3`、`succeeded=3`，评论行与指标快照各落库；第二次不再新增评论行、
  同日指标仍 1 行/目标；过滤调用只处理对应目标，`limit=1` 只抓 1 条评论

### Requirement: 批量失败隔离与平台短路

单目标抓取/落库失败 MUST 不中断整批，该目标记 `ok=false` 与 `error`；同目标 comments 失败仍 MUST
继续 metrics。目标返回 `login_required` 或 `platform_paused` 时，同目标剩余 kind 与同平台后续目标 MUST
标 `skipped=true` 且 MUST NOT 再触网；`skipped_platforms` MUST 记录平台与原因。非平台级失败 MUST NOT
短路其他 URL。

#### Scenario: 单条失败隔离与登录态短路

- **WHEN** 首目标 metrics 抛错，同平台第二 url 评论返回 `login_required`，另一平台目标正常
- **THEN** 首目标 `ok=true`、`metrics.ok=false`；第二 url `comments.ok=false`、`metrics.skipped=true`；
  同平台剩余 url `skipped=true` 且零触网；`skipped_platforms` 含该平台 `login_required`；另一平台仍成功；
  `targets == succeeded + failed + skipped`

#### Scenario: 平台熔断后零触网

- **WHEN** xiaohongshu 处于 paused 状态时调 `content_sync()`
- **THEN** 所有 xiaohongshu 目标 `skipped=true`，`skipped_platforms.xiaohongshu=="platform_paused"`，
  transport 零调用；其他平台目标正常同步
