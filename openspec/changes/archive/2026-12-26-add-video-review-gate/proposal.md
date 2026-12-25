---
lane: deep
stories: [us-cvl-review-gate]
---

# Proposal: add-video-review-gate

## Why

蓝图 `caas-video-loop` 的 `us-cvl-review-gate`（「审片闸：reviewed 之前不得进入发布确认清单」）
目前是 draft，没有任何实现：M1 的状态机允许 `produced → reviewed`，`content_item_update` 可以写
`review` JSON，但**谁来判断 passed、没过审片闸能不能登记分发**这两件事全仓没有代码。

现状的漏洞：
1. 任何调用方都能 `content_item_update(item_id, status="reviewed")` 把内容推过审片位，
   不需要任何审片结论；
2. `publish_record(slug, platform)` 只看 `assets.slug` 存在与否就写 `distribution` 行——
   即使对应 content_item 还停在 `scripted` / `produced` 也照样登记成功。

本 change 把审片闸落成三件事（对应蓝图两条 acceptance）：
- **审片结论入口 `review_submit`**：审片位把四查（素材版权 / 字幕 / 事实断言 / 平台合规）结论写进
  `content_item.review`；`passed=true` 时把状态从 `produced` 推进到 `reviewed`；`passed=false`
  保持 `produced` 并把 `issues` 记进 review（`issues` 为空 MUST 拒绝——不通过必须说清问题）；
- **状态前置闸**：`content_item_update` 把状态推向 `reviewed` 时，合并后的 `review.passed` 必须是
  `true`，否则拒绝（堵掉绕过 `review_submit` 的旁路）；
- **分发登记闸**：`publish_record` 在写 `distribution` 之前，若存在同 slug 的 content_item 且其状态
  不在 `reviewed` 或之后，MUST 拒绝（`ValueError`），错误信息含**当前状态**与「**需先过审片闸**」；
  没有同 slug content_item 的旧资产不受影响（老调用方零变化）。

本 change 是 decision_program 的第 7 个里程碑（M7，审片闸—— 蓝图里剩余两条 draft 故事之一；
`us-cvl-fleet-cadence` 等 fleet manifest 上架后再立）。

**非目标**：审片内容的自动判定（版权/字幕/事实断言/合规的自动检查器——审片位由智能体或人做判断，
本 change 只落「结论怎么写、状态怎么推、分发怎么拦」）；审片 UI / 审片队列列表工具
（`content_item_list(status="produced")` 可当待审队列）；fleet cadence；真实分发（`publish_*` 既有面不动）。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/review.py`**：
   - 常量：`REVIEW_CHECKS = ("copyright", "captions", "claims", "platform_policy")`、
     `REVIEWED_OR_LATER = ("reviewed", "confirmed", "publishing", "published", "engaging",
     "analyzed", "learned")`、`REVIEW_VERSION = 1`。
   - `review_submit(content_item_id, passed, issues=None, checks=None, reviewer="agent", note=None) -> dict`：
     校验（bool passed / passed=false 必须带 issues / checks 键白名单且与 passed 不矛盾 / 状态必须
     `produced`）→ 组装 review JSON → `passed=true` 经 M1 写路径推进 `reviewed`；
     `passed=false` 只写 review、状态保持 `produced`。
   - `distribution_gate_error(slug) -> str | None`：查同 slug content_item，状态不在 `REVIEWED_OR_LATER`
     → 返回含当前状态与「需先过审片闸」的消息；无 content_item 或不早于 reviewed → None。
2. **本地 MCP 工具 +1（`mcp-server/mcp_server/tools/content_loop.py`）**：
   `review_submit(content_item_id, passed, issues=None, checks=None, reviewer="agent", note=None)`；
   并在 `content_item_update` 加「reviewed 前置闸」：目标状态为 `reviewed` 时合并后的
   `review.passed` 必须为 `True`，否则返回 `{ok:false, error:"review_required", message}` 且不写库。
   1 个新工具仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 49）。
3. **分发登记闸（`mcp-server/mcp_server/tools/publish.py` 的 `publish_record`）**：
   `asset = get_asset_by_slug(slug)` 之后调 `distribution_gate_error(slug)`；有消息 → `raise ValueError(msg)`
   （在 `insert_distribution` / `upsert_variant` / `update_asset_stage` 之前，不产生任何写副作用）。
4. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED` 加 `review_submit`、
   `mcp-server/tool-surface.json` 的 `content-loop` 组加 `review_submit`、
   `tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（48 → 49）。
5. **测试**：
   - `tests/test_content_loop_review.py`（纯层 + 工具层，tmp sqlite）：
     `review_submit` 通过/不通过/各类非法入参 / 状态不对；`content_item_update` reviewed 旁路被拒；
     `distribution_gate_error` 各状态判定。
   - `tests/test_content_loop_review_gate.py`（`publish_record` 闸，tmp sqlite，`insert_asset` 造资产）：
     未过审 → `ValueError` 含状态与「需先过审片闸」且 distribution 0 行；reviewed 后 → 成功 1 行；
     无 content_item 的旧 slug → 照常成功。
6. **故事探针**：`mcp-server/scripts/story_probe_review_gate.py`（卡 1.3，终端 implement 卡）承接
   `acc-cvl-review-1` / `acc-cvl-review-2` 两条场景证据。