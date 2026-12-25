# engagement-collection Specification

## Purpose
把已发布内容在平台上的评论拉回统一台账：平台返回形状 → canonical 评论行 → 幂等落
`comment_threads` → 可按内容/平台/分类查回。本能力只做只读采集的落库半边，不发送任何回复。

## Requirements

### Requirement: 评论归一化适配器

`engagement_collect(content_item_id, platform, raw, platform_post_id=None)` SHALL 用 platform
对应适配器把平台返回形状归一成 canonical 评论行（platform_comment_id、parent_id、author、
text、created_at，可选 like_count）。适配器注册表 MUST 至少含 `xiaohongshu` 与 `douyin`；
未注册平台 MUST 返回 `{ok: false, error: "unknown_platform", available: [...]}`（不抛异常、不写库）。

#### Scenario: 小红书形状归一化含二级回复

- **WHEN** raw 是小红书评论返回形状：`data.comments[]` 每项有 id / content / create_time / user_info.nickname / sub_comments[]
- **THEN** canonical 行数 = 一级评论数 + 二级回复数
- **AND** 二级回复的 `parent_id` 等于其一级评论的 `platform_comment_id`
- **AND** `author` 取 `user_info.nickname`，`text` 取 `content`

#### Scenario: 抖音形状归一化

- **WHEN** raw 是抖音评论返回形状：`comments[]` 每项有 cid / text / create_time / user.nickname / reply_comment[]
- **THEN** canonical 行数 = 一级 + 二级，二级 `parent_id` 指向其一级 `cid`

#### Scenario: 未注册平台

- **WHEN** `engagement_collect(item_id, platform="kuaishou", raw={...})`
- **THEN** 返回 `ok=false`、`error="unknown_platform"`，`available` 含 `xiaohongshu` 与 `douyin`
- **AND** `comment_threads` 不新增任何行

### Requirement: 评论幂等落库

`engagement_collect` MUST 以 `(platform, platform_comment_id)` 为键 upsert 到 `comment_threads`：
首次插入时 `first_seen_at = last_seen_at = 采集时刻`，重复采集 MUST 只刷新 `last_seen_at`
（`first_seen_at` 不变）且 MUST NOT 新增行。写入行的 `content_item_id` MUST 等于传入的
content_item id，`status` 默认 `new`。返回值 MUST 含 `ok`、`seen`、`inserted`、`updated`。

#### Scenario: 同一 payload 重复采集幂等

- **WHEN** 对同一 content_item 用同一 payload 连续调两次 `engagement_collect`
- **THEN** 第二次 `inserted=0`，`comment_threads` 总行数不变，每行 `first_seen_at` 不变

#### Scenario: payload 内重复评论只入一行

- **WHEN** payload 里同一 platform_comment_id 出现两次
- **THEN** 该评论在 `comment_threads` 只有一行

### Requirement: 坏 payload 结构化失败

raw 不是可解析的评论文本数据（不是 dict / 没有评论数组 / 条目缺 id 或缺文本）时
`engagement_collect` MUST 返回 `{ok: false, error: ...}`（文案指明缺失字段），
且 MUST NOT 写入任何 `comment_threads` 行。

#### Scenario: 空对象

- **WHEN** `engagement_collect(item_id, platform="xiaohongshu", raw={})`
- **THEN** 返回 `ok=false`，error 含缺失的字段名，`comment_threads` 仍为 0 行

#### Scenario: 条目缺 id

- **WHEN** payload 的某条评论缺 id 字段
- **THEN** 返回 `ok=false` 并指明缺 id 的条目，整批不落库

### Requirement: 评论查询

`engagement_list(content_item_id=None, platform=None, category=None, status=None, limit=50)`
SHALL 返回 `{threads: [...], count: N}`，按 `first_seen_at` 倒序，可按 content_item / platform /
category / status 过滤，`limit` 生效。每条 thread MUST 含 platform、platform_comment_id、
parent_id、author、text、category、status、first_seen_at、last_seen_at。

#### Scenario: 按内容查回刚采集的评论

- **WHEN** 采集过一条 content_item 的 3 条评论后调 `engagement_list(content_item_id=该 id)`
- **THEN** 返回 3 条，`count=3`

#### Scenario: 只看一级评论

- **WHEN** 采集结果里既有 parent_id 为空的一级评论也有二级回复，调 `engagement_list` 后按 parent_id 过滤
- **THEN** 能区分一级（parent_id 为空）与二级（parent_id 非空）

#### Scenario: limit 生效

- **WHEN** 有 5 条评论时调 `engagement_list(content_item_id=..., limit=2)`
- **THEN** `threads` 长度 ≤ 2
