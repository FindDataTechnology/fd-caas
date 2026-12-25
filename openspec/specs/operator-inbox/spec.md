# operator-inbox Specification

## Purpose
闸口待办读面：用一个只读工具 `inbox_list` 把「今天等运营者拍板的事」按四组列出来 ——
待审片（`produced`）/ 待确认发布（`reviewed`）/ 待审回复草稿（`pending_review`，带未发送的 out
草稿）/ 已升级给人的高意向（`escalated`），带全量计数与每条的展示字段。

## Requirements

### Requirement: 闸口待办四组聚合读面

`inbox_list(limit=20)` MUST 返回 `{ok:true, generated_at, limit, counts, review, confirm, reply, escalated}`：
`review` = content_item `status="produced"`；`confirm` = `status="reviewed"`；`reply` = comment_thread
`status="pending_review"`；`escalated` = `status="escalated"`。`counts` MUST 为四组的全量条数（不受 limit
截断），四个列表 MUST 最多各 `limit` 条；其他状态的条目 MUST 不出现在任何一组。

#### Scenario: 四组只列对应状态的条目

- **WHEN** 台账有 produced / reviewed / published 各 1 条 content_item，线程有 1 条 pending_review、1 条 escalated、1 条 replied
- **THEN** `review` 只有 produced 那条、`confirm` 只有 reviewed 那条、`reply` 只有 pending_review 那条、
  `escalated` 只有 escalated 那条；published 的 item 与 replied 的线程不出现；`counts == {"review":1,"confirm":1,"reply":1,"escalated":1}`

#### Scenario: 空台账返回全 0 不抛错

- **WHEN** 空库（没有任何 content_item 与评论线程）调 `inbox_list()`
- **THEN** 返回 `ok=true`，四组都是 `[]`，`counts` 四键全 0，不抛异常

### Requirement: 待审片 / 待确认条目字段

`review` 与 `confirm` 每条 MUST 含 `id` / `slug` / `title` / `status` / `updated_at`，并按
`updated_at DESC, id ASC` 排序。

#### Scenario: 待审片条目带定位字段

- **WHEN** 一条 status=produced 的 content_item（slug、title 非空）出现在 `review` 组
- **THEN** 该条含 `id`、`slug`、`title`、`status=="produced"`、`updated_at`；两条 produced 按 updated_at 倒序排

### Requirement: 待审回复条目带草稿与 lead 标记

`reply` 每条 MUST 含 `thread_id` / `content_item_id` / `platform` / `author` / `text` / `category` /
`sentiment` / `last_seen_at` / `message_id` / `draft_text` / `drafted_by` / `lead`。`message_id` /
`draft_text` / `drafted_by` MUST 取该线程最新一条 `direction='out' AND sent_at IS NULL` 的草稿（没有则
`None`）；`lead` MUST 为 `category ∈ reply policy 的 lead_categories`（策略文件不可读时按默认
`["intent","consult"]` 判，不抛错）。

#### Scenario: 待审回复带最新未发草稿

- **WHEN** 一条 pending_review 线程有两条未发送 out 草稿与一条已 sent out 消息
- **THEN** 该条 `message_id` / `draft_text` / `drafted_by` 等于 id 最大的那条未发送草稿；已 sent 消息不被选中

#### Scenario: 没有草稿的 pending_review 线程

- **WHEN** 一条 pending_review 线程没有任何 out 草稿
- **THEN** 该条仍在 `reply` 组，`message_id` / `draft_text` / `drafted_by` 均为 `None`，不抛错

#### Scenario: lead 由策略判定

- **WHEN** 默认策略（lead_categories=["intent","consult"]）下线程 category=consult / category=other
- **THEN** 前者 `lead is True`，后者 `lead is False`

### Requirement: 升级条目字段

`escalated` 每条 MUST 含 `thread_id` / `content_item_id` / `platform` / `author` / `text` / `category` /
`sentiment` / `last_seen_at`，按 `last_seen_at DESC, thread_id ASC` 排序。

#### Scenario: 升级线程出现在升级组

- **WHEN** 一条 `engagement_record(outcome="escalated")` 之后线程 status=escalated
- **THEN** 该线程出现在 `escalated` 组且含 `thread_id` / `platform` / `author` / `text` / `category`

### Requirement: 只读与 limit 校验

`inbox_list` MUST NOT 写入或修改任何表（含 `reply_log`）：调用前后所有表行数不变。`limit` MUST 为
1..100 的 int（bool 不算）：非法值 MUST 返回 `{ok:false, error:"invalid_limit", allowed:"1..100"}`
且不抛异常、不落库。

#### Scenario: 非法 limit 被拒

- **WHEN** 调 `inbox_list(limit=0)`、`inbox_list(limit=101)`、`inbox_list(limit="20")`、`inbox_list(limit=True)`
- **THEN** 都返回 `ok=false, error="invalid_limit", allowed="1..100"`

#### Scenario: 调用前后各表行数不变

- **WHEN** 台账里有 1 条 produced item 与 1 条 pending_review 线程（各表行数快照）时调 `inbox_list()`
- **THEN** 调用后所有表行数与快照逐一相等，`review` 与 `reply` 组各 1 条
