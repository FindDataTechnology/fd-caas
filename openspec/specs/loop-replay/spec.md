# loop-replay Specification

## Purpose
闭环回放面：给一个 content_item 的 id 或 slug，把这条内容的全链事件（立项 / 审片 / 分发 / 评论 / 回复 /
指标快照 / 复盘 note）按时间升序拼成一屏，并给出各段全量计数。

## Requirements

### Requirement: 全链事件回放读面

`content_item_timeline(item_id_or_slug, limit=100)` MUST 返回 `{ok:true, item, counts, events, limit, truncated}`：
`item` 为 content_item 行（JSON 列已解码，含 `distributions`）；`events` MUST 按 `at` 升序（`at` 为 `None`
的排最后），每条 MUST 含 `type` 与 `at`；id 与 slug 都 MUST 可定位同一条 item；找不到 MUST 返回
`{ok:false, error:"not_found"}`。

#### Scenario: id 与 slug 查到同一条回放

- **WHEN** 对同一条 content_item 分别用 item id 与 slug 调 `content_item_timeline`
- **THEN** 两次 `ok is True`、`item["id"]` 相同、`events` 相同

#### Scenario: 未知 id 返回 not_found

- **WHEN** 用不存在的 id 调 `content_item_timeline("no-such-item")`
- **THEN** 返回 `ok=false, error="not_found"`，不抛异常

### Requirement: 七类事件取值

`events` 的 `type` MUST 取自 `EVENT_TYPES = ("created","review","distribution","comment","reply","metrics","note")`，
`at` 取各自的时间列：`created`→item `created_at`；`review`→`review.reviewed_at`（无则 `updated_at`）；
`distribution`→`published_at`（无则 `created_at`）；`comment`→线程 `first_seen_at`；`reply`→`sent_at`（未发
为 `None`）；`metrics`→`fetched_at`；`note`→`created_at`。时间可解析为 ISO 时按真实时刻排序，不可解析时按
原字符串字典序，`at` 为 `None` 的排最后；同一时刻保持 created→review→distribution→comment→reply→metrics→note 顺序。

#### Scenario: 七类事件齐全且升序

- **WHEN** 对带审片通过、已分发、评论、out 回复、指标快照、lesson 的 item 调 `content_item_timeline`
- **THEN** 事件 `type` 集合等于 `EVENT_TYPES` 七类；按 `at` 升序（`at is None` 的 `reply` 草稿排最后）

### Requirement: 各类型字段

各类事件 MUST 带下列字段：`created` 含 `slug/title`；`review` 含 `passed/issues/checks/reviewer/note`；
`distribution` 含 `platform/url/status/recipient`；`comment` 含 `thread_id/platform/author/text/category/sentiment/status`；
`reply` 含 `message_id/thread_id/platform/text/drafted_by/approved_by/sent`；`metrics` 含
`snapshot_id/platform/status/metrics`；`note` 含 `note_id/kind/note/confidence/expires_at`。

#### Scenario: 事件字段可读

- **WHEN** 对全链 item 调 `content_item_timeline`
- **THEN** `review` 事件 `passed is True`；`distribution` 事件 `platform=="xiaohongshu"` 且 `url` 非空；
  `comment` 事件带 `author` 与 `text`；`reply` 已发事件 `sent is True`、草稿事件 `sent is False` 且 `at is None`；
  `metrics` 事件 `status=="ok"`；`note` 事件 `kind=="lesson"` 且 `note` 为 dict

### Requirement: counts 与 limit 截断

`counts` MUST 含 `events` / `comments` / `replies` / `distributions` / `metrics` / `notes` 六个全量计数（不受
limit 截断）。`events` MUST 最多 `limit` 条（按升序取前 limit 条）；被截断时 `truncated` MUST 为 `true`，
否则 `false`。`limit` MUST 为 1..500 的 int（bool 不算），非法 MUST 返回
`{ok:false, error:"invalid_limit", allowed:"1..500"}`。

#### Scenario: limit 截断事件但 counts 仍为全量

- **WHEN** 回放事件多于 2 条时调 `content_item_timeline(item_id, limit=2)`
- **THEN** `len(events) == 2`、`truncated is True`、`counts["events"]` 等于未截断的事件总数、各段计数为全量

#### Scenario: 非法 limit 被拒

- **WHEN** 调 `content_item_timeline(item_id, limit=0)` 或 `limit=501` 或 `limit="9"` 或 `limit=True`
- **THEN** 都返回 `ok=false, error="invalid_limit", allowed="1..500"`

### Requirement: 回放只读与空链

`content_item_timeline` MUST NOT 写入或修改任何表（调用前后所有表行数不变）。只有 `created` 事件的
`idea` 级 content_item MUST 返回 `events` 恰 1 条 `created`、其余 counts 全 0、`truncated is False`。

#### Scenario: 空链只有 created 且全 0

- **WHEN** 对停在 `idea` 的 content_item（无审片 / 分发 / 评论 / 指标 / note）调 `content_item_timeline`
- **THEN** `ok is True`、`events` 只有 1 条 `type=="created"`、
  `counts == {"events":1,"comments":0,"replies":0,"distributions":0,"metrics":0,"notes":0}`、`truncated is False`

#### Scenario: 调用前后各表行数不变

- **WHEN** 台账各表行数快照后调 `content_item_timeline`
- **THEN** 调用后所有表行数与快照逐一相等
