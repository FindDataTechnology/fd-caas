# content-ledger Specification

## Purpose
一条内容从选题到复盘只有一个 `content_item` 对象：带状态机、全生命周期字段，以及与既有
`assets.slug` / `distribution` 的按 slug 关联读。让「为什么做、做到哪、发到哪」有单一读面。

## Requirements

### Requirement: content_item 台账对象

系统 SHALL 在 `data/vaas.db` 提供 `content_items` 表（列：id、slug、title、campaign、status、
source_evidence、script、storyboard、review、variants、engagement、created_at、updated_at）
并提供 `content_item_create` / `content_item_get` / `content_item_list` 三个工具，
按 id 或 slug 读到一条 content_item（JSON 列解码成对象）。新建的行 status MUST 为 `idea`。

#### Scenario: 新建一条内容

- **WHEN** 调用 `content_item_create(title="首条内容", slug="demo-1")`
- **THEN** 返回带 `id` 的行，`status` 为 `idea`，`created_at` 与 `updated_at` 非空
- **AND** `content_item_get(该 id)` 返回同一行

#### Scenario: 按 slug 读取并带出分发

- **WHEN** 一条 content_item 的 slug 等于 `assets.slug`，且 `distribution` 表有该 asset 的小红书与抖音两行
- **THEN** `content_item_get(slug)` 返回的 `distributions` 列表含这两条（platform / url / status）

#### Scenario: 列表可按状态过滤

- **WHEN** 库里有 idea 与 published 两条 content_item，调 `content_item_list(status="published")`
- **THEN** 只返回 published 的那条

### Requirement: content_item 状态机

状态链 MUST 固定为 `idea→scripted→produced→reviewed→confirmed→publishing→published→engaging→analyzed→learned`。
`content_item_update` 更新 status 时 MUST 校验跃迁：只允许沿链前进一步、同状态幂等，
以及打回（`produced→scripted`、`reviewed→produced`、`reviewed→scripted`、`confirmed→reviewed`）。
非法跃迁 MUST 拒绝并抛 `ValueError`，文案 MUST 含当前状态与允许的下一状态。

#### Scenario: 链上依次推进

- **WHEN** 依次对同一条 content_item 调 `content_item_update(status=...)` 从 `idea` 推进到 `learned`
- **THEN** 每一步 `content_item_get` 返回的 status 等于传入值

#### Scenario: 非法跃迁被拒

- **WHEN** 对 status=`idea` 的 content_item 调 `content_item_update(status="published")`
- **THEN** 抛 `ValueError`（文案含 `idea` 与允许的 `scripted`），库里该行 status 仍为 `idea`

#### Scenario: 打回合法

- **WHEN** 对 status=`reviewed` 的 content_item 调 `content_item_update(status="produced")`
- **THEN** 成功，status 变为 `produced`

#### Scenario: 更新既有字段同步刷新 updated_at

- **WHEN** 对一条 content_item 调 `content_item_update(script={...})`（不改 status）
- **THEN** `script` 被写回且 `updated_at` 变化（>= 原值）

### Requirement: 旧库幂等升级

对旧版 `vaas.db`（只有 `assets` / `distribution` 且已有行）调 `init_schema` MUST 幂等创建
5 张新表（`content_items` / `comment_threads` / `comment_messages` / `metrics_snapshots` /
`content_notes`），MUST NOT 删除或改写既有 `assets` / `distribution` 行；重复调两次 MUST 不报错。

#### Scenario: 旧库升级不丢数据

- **WHEN** 在一个只有 `assets`、`distribution` 且已有行的旧库上连续调两次 `init_schema`
- **THEN** 五张新表都存在，旧的 assets / distribution 行仍在

#### Scenario: 新库一次建齐

- **WHEN** 在一个空文件上首次调 `init_schema`
- **THEN** 五张新表与既有表都在，`content_items.status` 的默认值是 `idea`
