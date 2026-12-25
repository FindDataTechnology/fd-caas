---
lane: deep
stories: [us-cvl-lessons-feedback]
---

# Proposal: add-video-content-attribution

## Why

用户 2026-12-25 拍板「先串起来 → 再补环」的三期路线（《视频解决方案深度优化方案》§6 P0），
蓝图 `product-blueprints/caas-video-loop.yaml`（v2）把「归因 v0」写成 story
`us-cvl-lessons-feedback`。本 change 是 decision_program 的第 2 个里程碑（M2），紧接
`add-video-content-loop`（M1）之后：

1. **M1 把数据落进来了，但没人消费**：`add-video-content-loop` 建了 `metrics_snapshots` 与
   `comment_threads`，也建了 `content_notes`（`database.py` 的 `init_schema`），但全仓还没有
   任何写 `content_notes` 的代码，也没有读它的工具 —— `content_notes` 是死表。
2. **没有归因就没有回喂**：选题（`fd-vaas-brainstorm`）与编导（`fd-vaas-storyboard`）读不到
   上一轮的数据结论；闭环断在「data → lesson」这一跳。
3. **归因纪律必须写进代码**：方案 §5.3「样本 <3 条不下因果结论，只记观察；每条 lesson 必须带
   evidence 与 confidence；`expires_at` 默认 30 天到期失效」，以及蓝图 acceptance 的
   「文案明确标注『相关（小样本，非因果）』」「样本不足返回 insufficient_sample 不伪造结论」。

本 change 只做**确定性归因 v0**（读库 → 规则 → 写 `content_notes` kind=lesson → 可查回）。
账号画像 `profile`（content_notes kind=profile）、真实数据抓取（M4）、回复闸（M6）、剪辑环（M5）、
团队编制（M3）不在本 change。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/attribution.py`**：
   - `select_eligible_items(conn, min_days=2)`：eligible = `status ∈ {published, engaging, analyzed, learned}`
     且其 **ok 快照**覆盖 ≥ `min_days` 个不同 UTC 日（`substr(fetched_at,1,10)`）的 content_item。
   - `derive_lessons(conn, min_items=3, min_days=2, ttl_days=30, now=None)`：
     样本门（eligible < `min_items` → `{ok: false, error: "insufficient_sample", have, need, message}`，
     **一行不写**）；过闸后按 3 条确定性规则（平台对比 / 头部内容 / 评论量）产出 lesson，
     upsert 到 `content_notes`（id 确定 → 重跑同 id 更新不追加），每条带 `evidence` / `confidence` /
     `sample_size`，observation 文案必含「相关（小样本，非因果）」，`expires_at = now + ttl_days`。
   - `list_lessons(conn, content_item_id=None, valid_only=True, limit=50, now=None)`：
     读 `content_notes`（kind=lesson），`valid_only` 过滤 `expires_at` 过期行。
2. **本地 MCP 工具面 +2（`mcp-server/mcp_server/tools/content_loop.py`）**：
   `lessons_derive(min_items=3, min_days=2, ttl_days=30)`、`lessons_list(content_item_id=None, valid_only=True, limit=50)`。
   仅本地 stdio 面（进 `HOSTED_EXCLUDED`，hosted 仍 23 工具；stdio 38 → 40）。
3. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED`、`mcp-server/tool-surface.json`
   的 `content-loop` 组加 2 个工具、`tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（38 → 40）。
4. **测试**：`tests/test_content_loop_attribution.py`（规则与样本门单测）、
   `tests/test_content_loop_attribution_tools.py`（工具面 + 注册）。纯 stdlib + 既有 sqlite 层，无新依赖。
5. **故事探针**：`mcp-server/scripts/story_probe_content_attribution.py`（终端 implement 卡 1.3 承接
   `acceptance.yaml` 的 2 条场景证据 acc-cvl-lessons-1 / acc-cvl-lessons-2）。
6. **蓝图**：`us-cvl-lessons-feedback` 由 draft 升 ready，`links.changes: [add-video-content-attribution]`，
   blueprint version 1 → 2。

## Capabilities

### New Capabilities

- `lessons-attribution`: 归因 v0 —— 样本门（insufficient_sample 不写库）、3 条确定性规则
  （平台互动率对比 / 头部内容 / 评论量）、lesson 形状（evidence / confidence / sample_size /
  「相关（小样本，非因果）」/ expires_at）、幂等 upsert、按有效期读回（lessons_derive / lessons_list）。

### Modified Capabilities

- `unified-mcp-interface`: 本地 stdio 工具面从 38 个增至 40 个（+lessons_derive / lessons_list），
  hosted 面保持 23 个不变；`tool-surface.json` 的 `content-loop`（internal）组加 2 个工具。

## Impact

- 改：`mcp-server/mcp_server/tools/content_loop.py`、`mcp-server/mcp_server/main.py`、
  `mcp-server/tool-surface.json`、`mcp-server/tests/test_hosted_surface.py`、
  `product-blueprints/caas-video-loop.yaml`（v2）
- 新：`mcp-server/mcp_server/content_loop/attribution.py`、
  `mcp-server/tests/test_content_loop_attribution.py`、`mcp-server/tests/test_content_loop_attribution_tools.py`、
  `mcp-server/scripts/story_probe_content_attribution.py`
- 依赖：**基于 `add-video-content-loop`（M1）的分支**（`drive/add-video-content-loop`，`127178e`）；
  M1 的 `content_items` / `metrics_snapshots` / `comment_threads` / `content_notes` 表与 `content_loop` 包
  是本 change 的读面与落点。M1 未合入 main 前，本 change 的 base 是 M1 分支（stacked）。
- 不改：`content_loop/{state,store,adapters,collect}.py` 既有语义、`publish_*`、渲染面；
  hosted 工具面（仍 23 个）。

## Non-Goals

- 不做真实数据抓取（小红书 / 抖音 fetcher，M4 `add-video-engagement-fetch`）。
- 不做 `profile`（账号画像，content_notes kind=profile）与画像回写（P2）。
- 不做因果推断 / 显著性检验：v0 只报「相关（小样本，非因果）」+ confidence ≤ 0.5。
- 不做回复（M6）、剪辑环（M5）、团队编制（M3）、审片闸（us-cvl-review-gate）。
- 不改 `content_notes` 表结构（M1 已建：id / kind / content_item_id / note / confidence / expires_at / created_at）。

## Stories

- `us-cvl-lessons-feedback`（caas-video-loop v2，ready）：归因 v0 —— 把 `metrics_snapshots` 与
  `comment_threads` 聚合成 `content_notes` kind=lesson（带 evidence / confidence / sample_size，
  标「相关（小样本，非因果）」），样本不足返回 `insufficient_sample` 不伪造结论；`lessons_list`
  在下一轮选题时按内容/有效期读回。