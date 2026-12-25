# lessons-attribution Specification

## Purpose
归因 v0：把已发布内容的 `metrics_snapshots` 与 `comment_threads`（M1 已落库）按确定性规则聚合成
`content_notes`（kind=`lesson`），每条带 evidence / confidence / sample_size，并明确标注
「相关（小样本，非因果）」；样本不足时不产出 lesson（`insufficient_sample`），绝不伪造结论。
提供 `lessons_derive` / `lessons_list` 两个本地工具，让选题位与编导位在下一轮能按内容与有效期读回。

## Requirements

### Requirement: 归因样本门

`lessons_derive(min_items=3, min_days=2, ttl_days=30)` SHALL 先算 eligible content_item：
`content_items.status ∈ {published, engaging, analyzed, learned}` 且其 `ok` 快照
（`payload.status == "ok"` 且 `payload.metrics` 五键 views/likes/comments/collects/shares 齐全且为数字）
覆盖 ≥ `min_days` 个不同 UTC 日（`fetched_at` 前 10 位）。eligible 数 < `min_items` 时 MUST 返回
`{ok: false, error: "insufficient_sample", have, need, message}`，且 MUST NOT 写入或修改任何
`content_notes` 行。

#### Scenario: 样本不足不产出 lesson

- **WHEN** 只有 1 条已发布 content_item 有 2 天 ok 快照，调 `lessons_derive()`
- **THEN** 返回 `ok=false`、`error="insufficient_sample"`、`have=1`、`need=3`，`message` 非空
- **AND** `content_notes` 表仍为 0 行，`lessons_list()` 返回 `count=0`

#### Scenario: 样本充足过闸

- **WHEN** 3 条已发布 content_item 各有 ≥2 天 ok 快照，调 `lessons_derive()`
- **THEN** 返回 `ok=true`，`written >= 1`，`sample_size.items == 3`，`sample_size.days >= 2`

### Requirement: 归因 v0 规则

过闸后 `lessons_derive` MUST 按三条确定性规则产出 lesson 并 upsert 到 `content_notes`（kind=`lesson`）：
A 平台对比（≥2 个平台各有有效互动率且最高平台均值 ≥ 最低平台均值 × 1.2，id=`lesson-platform-<top>`，
note.kind=`format`）；B 头部内容（互动率最高的 eligible item，id=`lesson-top-item-<item_id>`，note.kind=`topic`）；
C 评论量（评论总数 > 0 且最高那条 ≥ max(2, 2 × 均值)，id=`lesson-comment-top-<item_id>`，note.kind=`topic`）。

#### Scenario: 头部内容写出 top item lesson

- **WHEN** 3 条已发布 item（互动率 16% / 7.5% / 4.5%）各有 2 天快照与若干评论，调 `lessons_derive()`
- **THEN** 存在 `id = "lesson-top-item-<互动率最高 item 的 id>"` 的 lesson，`note.kind == "topic"`，
  `note.evidence.engagement_rate == 0.16`

#### Scenario: 平台互动率差触发规则 A

- **WHEN** 同一批 item 在 douyin 的最新 ok 快照互动率均值 ≥ xiaohongshu 的 1.2 倍
- **THEN** 出现 `id = "lesson-platform-douyin"` 的 lesson，`note.kind == "format"`，
  `note.evidence.baseline.platform == "xiaohongshu"`

#### Scenario: 评论量突出触发规则 C

- **WHEN** 某 eligible item 的评论数 ≥ 2 × 样本均值且 ≥ 2 条
- **THEN** 出现 `id = "lesson-comment-top-<该 item id>"` 的 lesson

### Requirement: lesson 形状与幂等

每条 lesson 的 `note` JSON MUST 含 `observation` / `evidence` / `sample_size` / `confidence` /
`related_not_causal`；`observation` MUST 含「相关（小样本，非因果）」；
`confidence = round(min(0.5, 0.1 × eligible 数), 2)`；`expires_at = now + ttl_days 天`（ISO 8601）。
同一 lesson id 重跑 MUST 更新该行（`ON CONFLICT(id) DO UPDATE`），MUST NOT 追加重复行。

#### Scenario: 写出带证据与样本量的 lesson

- **WHEN** `lessons_derive()` 写出 lesson 后查 `content_notes`
- **THEN** `note.observation` 含「相关（小样本，非因果）」；`note.evidence` 非空；
  `note.sample_size.items == 3`；`0 < note.confidence <= 0.5`；行 `confidence` 等于 `note.confidence`；
  `expires_at` 非空且晚于当前时间

#### Scenario: 重跑幂等

- **WHEN** 同一库连续调两次 `lessons_derive()`
- **THEN** `content_notes` 的 lesson 行数与 id 集合不变

### Requirement: lessons 读回

`lessons_list(content_item_id=None, valid_only=True, limit=50)` SHALL 返回
`{items: [...], count}`，只取 `content_notes.kind = 'lesson'`，每项含 id / kind / content_item_id /
note（解码对象）/ confidence / expires_at / created_at / expired。`valid_only=True` 时 MUST 过滤
`expires_at <= 当前时间` 的过期行；给了 `content_item_id` 时只返回该内容的 lesson；`limit` 生效。

#### Scenario: 读回刚写出的 lesson

- **WHEN** `lessons_derive()` 写出 lesson 后调 `lessons_list()`
- **THEN** 返回 `count >= 1`，items 含刚写出的 lesson id，且 `note` 为解码后的对象

#### Scenario: 过期 lesson 被过滤

- **WHEN** 一条 lesson 的 `expires_at` 已早于当前时间
- **THEN** `lessons_list(valid_only=True)` 不返回它；`lessons_list(valid_only=False)` 返回它且 `expired=true`

#### Scenario: 按 content_item 过滤

- **WHEN** 调 `lessons_list(content_item_id=<头部 item 的 id>)`
- **THEN** 只返回 `content_item_id` 等于该 id 的 lesson
