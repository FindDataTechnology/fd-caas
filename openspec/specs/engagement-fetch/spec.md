# engagement-fetch Specification

## Purpose
平台真实抓取（小红书 / 抖音）的入口：在 M1 的归一化 + 落库面之前，把平台侧评论与指标 JSON 拿回来。
默认关闭（`VAAS_PLATFORM_FETCH`），复用 fd-vaas-login 的 cookie 登录态，传输层可注入（CI 不发网络请求）。

## Requirements

### Requirement: 抓取开关门

`engagement_fetch` 与 `metrics_fetch` MUST 先过开关门：环境变量 `VAAS_PLATFORM_FETCH` 不为真值
（`1` / `true` / `on`，大小写不敏感）时 MUST 返回 `{ok:false, error:"fetch_disabled", message}`，
且 MUST NOT 读 cookie、MUST NOT 调 transport、MUST NOT 写库。未设时默认关。

#### Scenario: 开关未开

- **WHEN** `VAAS_PLATFORM_FETCH` 未设，调 `engagement_fetch(item_id, "xiaohongshu")`
- **THEN** 返回 `ok=false`、`error="fetch_disabled"`，transport 未被调用，`comment_threads` 不新增行

### Requirement: 登录态门与平台门

platform 不在 `FETCH_PLATFORMS = ("xiaohongshu", "douyin")` 时 MUST 返回 `{ok:false, error:"unknown_platform", available}`。
开关已开但 cookie 文件（`VAAS_COOKIE_DIR`，默认 `<repo>/.agents/skills/fd-vaas-publish-videos/scripts/upstream/cookies`
下 `xiaohongshu_uploader/account.json` 或 `douyin_uploader/account.json`）缺失、不可解析或 `cookies` 为空时
MUST 返回 `{ok:false, error:"login_required", platform, account_file}`。失败均不抛异常、不写库。

#### Scenario: 开关开但无登录态

- **WHEN** `VAAS_PLATFORM_FETCH=1` 且 cookie 目录下没有该平台 `account.json`，调 `engagement_fetch(item_id, "xiaohongshu")`
- **THEN** 返回 `ok=false`、`error="login_required"`，带 `platform` 与 `account_file`，`comment_threads` 不新增行

#### Scenario: 未注册平台

- **WHEN** `engagement_fetch(item_id, "kuaishou")`
- **THEN** 返回 `ok=false`、`error="unknown_platform"`，`available` 含 `xiaohongshu` 与 `douyin`

### Requirement: 可注入 transport

`fetch_comments(platform, url, *, transport=None, ...)` 与 `fetch_metrics(platform, url, *, transport=None)`
MUST 经 transport 取平台原始 JSON；contract 为 `transport(url, *, platform, kind, cookies, limit, cursor, timeout) -> dict`，
`kind ∈ {"comments", "metrics"}`。`transport` 缺省用 `get_transport()`，`set_transport(fn)` 可换，
`set_transport(None)` 复位。transport 抛异常或返回非 dict → `{ok:false, error:"fetch_failed", message}`。
模块 import 期 MUST NOT 要求网络或 patchright（默认 transport 懒加载）。

#### Scenario: 注入假 transport

- **WHEN** `set_transport(fake)` 后调 `fetch_comments("xiaohongshu", url)`
- **THEN** 返回 `ok=true` 且 `raw` 等于 fake 的返回值；fake 收到该 `url`、`platform="xiaohongshu"`、`kind="comments"` 与非空 `cookies`

#### Scenario: transport 抛错

- **WHEN** fake transport 抛 `RuntimeError("boom")`
- **THEN** 返回 `ok=false`、`error="fetch_failed"`，`message` 含 `boom`

#### Scenario: transport 返回非 dict

- **WHEN** fake transport 返回 `[1, 2]`
- **THEN** 返回 `ok=false`、`error="fetch_failed"`

### Requirement: engagement_fetch 解析内容与分发 url

`engagement_fetch(content_item_id, platform, url=None, limit=20)` MUST：item 不存在 →
`{ok:false, error:"not_found"}`；url 取显式 `url` → 否则 item 的 `distributions` 里 platform 匹配
且 url 非空的第一条 → 否则 `{ok:false, error:"missing_post_url"}`（不调 transport、不写库）。
通过门与抓取后返回 `{ok:true, platform, url, seen, inserted, updated}`。

#### Scenario: content_item 缺分发 url

- **WHEN** item 的 `distributions` 里没有该平台 url 且调用未传 `url`
- **THEN** 返回 `ok=false`、`error="missing_post_url"`，不调 transport、不写库

#### Scenario: 抓取评论首次落库

- **WHEN** 开关开 + 有登录态 + 假 transport 返回小红书评论形状（2 条一级 + 1 条二级），调 `engagement_fetch(item_id, "xiaohongshu")`
- **THEN** `ok=true`、`inserted=3`、`seen=3`；假 transport 收到的 url 等于该 item 的该平台分发 url；
  `comment_threads` 3 行，二级回复 `parent_id` 等于一级评论 `platform_comment_id`

### Requirement: 抓取后走既有归一化落库

`engagement_fetch` 拿到 raw 后 MUST 走与 `engagement_collect` 同一归一化 + upsert 路径写
`comment_threads`（同一 raw 结果与直接调 `engagement_collect` 一致，重复抓取 `inserted=0`）。
`metrics_fetch(content_item_id, platform, url=None)` MUST 走 `metrics_collect` 同一路径写快照，
`source="fetch:<platform>"`，返回 `{ok:true, snapshot_id, metrics, status}`。

#### Scenario: 再次抓取幂等

- **WHEN** 同一 item 用同一假 transport 再调一次 `engagement_fetch`
- **THEN** `inserted=0`、`updated=3`，`comment_threads` 总行数仍为 3

#### Scenario: 抓取指标写快照

- **WHEN** 开关开 + 假 transport 返回小红书指标形状（view_count/liked_count/comment_count/collected_count/share_count），调 `metrics_fetch(item_id, "xiaohongshu")`
- **THEN** `ok=true`；`metrics_query(content_item_id=item_id)` 有 1 条，`payload.status="ok"`，
  `payload.metrics` 五键等于 payload 数字，`source="fetch:xiaohongshu"`

#### Scenario: 关闭开关后不写快照

- **WHEN** 删去 `VAAS_PLATFORM_FETCH` 后再调 `metrics_fetch(item_id, "xiaohongshu")`
- **THEN** 返回 `ok=false`、`error="fetch_disabled"`，`metrics_query` 的快照数仍为 1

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
