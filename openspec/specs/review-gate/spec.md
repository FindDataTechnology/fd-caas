# review-gate Specification

## Purpose
审片闸：审片位把四查（素材版权 / 字幕 / 事实断言 / 平台合规）结论落进 `content_item.review`，只有
`passed=true` 的内容才能推进到 `reviewed` 并进入分发；未过闸的内容登记分发被拒（错误含当前状态与
「需先过审片闸」）。

## Requirements

### Requirement: 审片结论提交

`review_submit(content_item_id, passed, issues=None, checks=None, reviewer="agent", note=None)` MUST 校验：
`passed` 为 bool；`passed=false` 时 `issues` 非空；`checks` 键只允许 `REVIEW_CHECKS`（copyright / captions /
claims / platform_policy）且值为 bool，`passed=true` 时不得有 False 项；item 状态必须是 `produced`。
`passed=true` MUST 把 review JSON 写入 `content_item.review` 并推进状态到 `reviewed`；`passed=false` MUST 写入
review（含 issues）且保持 `produced`。非法入参 MUST 返回 `{ok:false, error}` 且不写库。

#### Scenario: 通过审片推进到 reviewed

- **WHEN** 对 status=produced 的 item 调 `review_submit(item_id, passed=True,
  checks={"copyright": True, "captions": True, "claims": True, "platform_policy": True}, reviewer="rv")`
- **THEN** 返回 `ok=true, passed=true, status="reviewed"`；`content_item_get` 的 `status=="reviewed"`、
  `review["passed"] is True`、`review["reviewer"]=="rv"`

#### Scenario: 不通过保持 produced 并记录 issues

- **WHEN** 对另一条 status=produced 的 item 调 `review_submit(item_id, passed=False, issues=["字幕有错别字"])`
- **THEN** 返回 `ok=true, passed=false, status="produced"`；`content_item_get` 的 `status=="produced"`、
  `review["passed"] is False`、`review["issues"] == ["字幕有错别字"]`

#### Scenario: 不通过必须带 issues

- **WHEN** `review_submit(item_id, passed=False)`（issues 为空）
- **THEN** 返回 `ok=false, error="issues_required"`，item 的 status 与 review 均不变

### Requirement: reviewed 状态前置闸

`content_item_update(item_id, status="reviewed", ...)` MUST 校验合并后的 review（本次传入的 review，否则取
item 现有 review）是 dict 且 `passed is True`，否则 MUST 返回 `{ok:false, error:"review_required", message}`
且不写库；状态不得绕过 `review_submit` 被推到 `reviewed`。

#### Scenario: 无审片结论不能推进 reviewed

- **WHEN** 对 status=produced 的 item 调 `content_item_update(item_id, status="reviewed")`（无 review），
  以及 `content_item_update(item_id, status="reviewed", review={"passed": False})`
- **THEN** 两次都返回 `ok=false, error="review_required"`，item 状态仍为 `produced`

### Requirement: 分发登记闸

`publish_record(slug, ...)` MUST 在写 `distribution` 之前调用 `distribution_gate_error(slug)`：存在同 slug 的
content_item 且其 status 不在 `REVIEWED_OR_LATER`（reviewed / confirmed / publishing / published / engaging /
analyzed / learned）时 MUST 抛 `ValueError`，消息含**当前状态**与「**需先过审片闸**」，且 MUST NOT 新增
distribution 行或改 asset stage；状态 ≥ reviewed 或无同 slug content_item 时 MUST 放行。

#### Scenario: 未过审片闸登记分发被拒

- **WHEN** content_item（slug=s1，status=produced）对应的 asset 上调
  `publish_record("s1", "xiaohongshu", url="https://x/1")`
- **THEN** 抛 `ValueError`，消息含 `produced` 与「需先过审片闸」；该 asset 的 `distribution` 行数为 0，
  asset stage 不变

#### Scenario: 过审后放行

- **WHEN** 对 s1 调 `review_submit(..., passed=True, checks=四查全 True)` 后再调 `publish_record("s1", "xiaohongshu", ...)`
- **THEN** 不抛异常，`distribution` 新增 1 行、asset stage 变为 `published`

#### Scenario: 没有 content_item 的旧资产不受闸

- **WHEN** 对一个没有同 slug content_item 的 asset 调 `publish_record`
- **THEN** 照常成功，`distribution` 新增 1 行
