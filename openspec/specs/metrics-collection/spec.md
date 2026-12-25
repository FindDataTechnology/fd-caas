# metrics-collection Specification

## Purpose
把已发布内容在各平台的互动数字按天落成快照（`metrics_snapshots`），供查询与后续归因使用。
失败如实记 error，不写假 0。

## Requirements

### Requirement: 指标归一化与采集

`metrics_collect(content_item_id, platform, raw, source=None, fetched_at=None)` SHALL 把平台
数据归一成 canonical metrics `{views, likes, comments, collects, shares}` 并写一行
`metrics_snapshots`（content_item_id、platform、fetched_at、source、payload）。payload JSON
MUST 形如 `{"status": "ok", "metrics": {...}, "raw": <原样 raw>}`；`fetched_at` 缺省取当前 UTC 时间
（ISO 8601 字符串）。返回值 MUST 含 `ok`、`snapshot_id`、`metrics`、`status`。

#### Scenario: 成功采集写入快照

- **WHEN** 对一条已发布 content_item 调 `metrics_collect(item_id, platform="xiaohongshu", raw=<含 播放/点赞/评论/收藏/转发 的 payload>)`
- **THEN** `metrics_snapshots` 新增一行，payload.status=`ok`，payload.metrics 含 views/likes/comments/collects/shares
- **AND** `metrics_query(content_item_id=item_id)` 能返回该快照

#### Scenario: 未注册平台的指标 payload 仍可采集（通用形状）

- **WHEN** platform 不在适配器注册表但 raw 已是 canonical 形状的 metrics 字典
- **THEN** 仍按 canonical 数字写入快照，并在 source 或 payload 里保留 platform 标记

### Requirement: 按天 upsert

同一 `(content_item_id, platform)` 在同一 UTC 日期（`fetched_at` 的前 10 位）MUST 只保留一行
`metrics_snapshots`：再次采集 MUST 更新该行的 `fetched_at` 与 `payload`，MUST NOT 追加第二行。

#### Scenario: 同日两次采集只留最新

- **WHEN** 同一天对同一 (content_item, platform) 先用 views=100 再用 views=200 各调一次 `metrics_collect`
- **THEN** 该 (content_item, platform, 当天) 只有一行，`metrics_query` 返回的 views 是 200

#### Scenario: 次日采集另起一行

- **WHEN** 换一天的 `fetched_at` 再调 `metrics_collect`
- **THEN** 该 (content_item, platform) 共两行，`metrics_query` 按 fetched_at 升序返回两条

### Requirement: 失败不写假 0

raw 标明失败（如 `{"status": "error", "error": "..."}`）或必填数字字段缺失/非数字时，
`metrics_collect` MUST 写一行 payload.status=`error`、payload.metrics=`null`、payload.error 记
原因的快照，MUST NOT 把缺失当 0；`metrics_query` 返回该行时 MUST 带 `status=error` 与 error 文案。

#### Scenario: error payload 写 error 行

- **WHEN** `metrics_collect(item_id, platform="douyin", raw={"status": "error", "error": "login expired"})`
- **THEN** 快照 payload.status=`error`、payload.metrics=`null`、payload.error 含 `login expired`
- **AND** 该快照里没有任何 0 值指标

#### Scenario: 数字字段缺失算失败

- **WHEN** raw 有 views 但缺 likes（不是数字）
- **THEN** 写 error 行并指明缺的字段名，不写 metrics

### Requirement: 指标查询

`metrics_query(content_item_id=None, platform=None, since=None, until=None, limit=100)` SHALL 返回
`{snapshots: [...]}`，按 `fetched_at` 升序；每条含 id、content_item_id、platform、fetched_at、
source、status、metrics、error。`since` / `until` 为 ISO 日期或时间戳前缀匹配（含边界）。

#### Scenario: 按内容查序列

- **WHEN** 某 content_item 有两天的小红书快照
- **THEN** `metrics_query(content_item_id=id)` 返回 2 条，按 fetched_at 升序

#### Scenario: 按时间窗过滤

- **WHEN** 用 `since=<第二天日期>` 查询
- **THEN** 只返回第二天及以后的那条快照
