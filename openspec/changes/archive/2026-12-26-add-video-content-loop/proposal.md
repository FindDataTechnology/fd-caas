---
lane: deep
stories: [us-cvl-content-item-ledger, us-cvl-engagement-collect, us-cvl-metrics-snapshot]
---

# Proposal: add-video-content-loop

## Why

用户 2026-12-25 拍板：把 CaaS 的「自动剪辑 → 自动分发」补成「剪辑 → 分发 → 评论搜集回复 →
数据归因」的闭环，并参考 GitHub 热门开源项目深度优化。蓝图 `product-blueprints/caas-video-loop.yaml`
（本仓首份产品蓝图，v1）把目标写成 8 条用户故事。

现状是断的，证据（均可在本仓复核）：

1. **没有内容级对象**：`mcp-server/mcp_server/db/database.py` 的 `init_schema` 只有
   `assets / variants / distribution / asset_history / generation_jobs / generation_usage / citations`；
   一条内容的全生命周期散在 `task.json`（`render.output + distribution[]`）、`assets.metadata`、人脑里。
2. **没有评论面**：全仓 grep 不到 comment 表或工具；`mcp-server/tools` 里没有 engagement_*。
3. **没有指标回写**：`mcp-server/mcp_server/tools/assets.py:74-77` 的 `assets_stats` 只按
   assets 的 type / stage / distribution.platform 计数，没有任何互动数字。
4. **没有归因与回喂**：无 lessons / content_notes，选题（fd-vaas-brainstorm）纯靠知识不读数据。
5. **工具面只有生成 + 发布两段**：`mcp-server/main.py` 的 `CANONICAL_TOOLS` = 23 hosted + 6 本地
   publish_* + 1 维护（reference_clips_check）= 30 个 stdio 工具，没有任何「内容台账 / 采集」工具。

本 change 是闭环第一段（蓝图 story us-cvl-content-item-ledger / us-cvl-engagement-collect /
us-cvl-metrics-snapshot）：先把**台账对象**与**两类只读采集的落库面**做出来。归因 v0
（us-cvl-lessons-feedback）、回复闸（us-cvl-reply-policy）、剪辑环（us-cvl-edit-edl）、
团队编制（us-cvl-fleet-cadence）是战役里的后续 change，不在本 change。

## What Changes

1. **台账扩表（`data/vaas.db`，幂等）**：`init_schema` 新增 5 张表
   （`content_items` / `comment_threads` / `comment_messages` / `metrics_snapshots` /
   `content_notes`），DDL 按蓝图方案 §5.5，全部 `CREATE TABLE IF NOT EXISTS`，
   旧库（只有 assets/distribution）跑一次即可升级，既有行不动。
2. **content_item 状态机 + 台账读写（新包 `mcp_server/content_loop/`）**：
   - `state.py`：`CONTENT_STATUSES`（idea→scripted→produced→reviewed→confirmed→publishing→
     published→engaging→analyzed→learned）+ `ALLOWED_TRANSITIONS` + `validate_transition()`；
     非法跃迁抛 `ValueError`（文案含当前状态与允许的下一状态）；打回（→scripted / →produced）合法。
   - `store.py`：create / get（按 id 或 slug，附带该 slug 在 `distribution` 表的 distributions）/
     list / update（带状态机校验与 `updated_at` 刷新）。
3. **采集适配器与落库（`mcp_server/content_loop/adapters.py` + `collect.py`）**：
   - `adapters.py`：`normalize_comments(platform, raw)` / `normalize_metrics(platform, raw)`，
     注册表 `ADAPTERS = {"xiaohongshu": ..., "douyin": ...}`；把平台返回形状归一成 canonical 行
     （评论：platform_comment_id / parent_id / author / text / created_at；指标：views / likes /
     comments / collects / shares），坏 payload 返回结构化错误。
   - `collect.py`：`upsert_comments()`（按 (platform, platform_comment_id) 幂等 upsert，
     first_seen_at 不变、last_seen_at 刷新）、`list_comments()`、`collect_metrics()`（同日同平台同
     content_item 只留一行 upsert；失败写 payload.status="error" + metrics=null，不写 0）、
     `query_metrics()`。
4. **本地 MCP 工具面（`mcp-server/mcp_server/tools/content_loop.py`）**：8 个工具 ——
   `content_item_create` / `content_item_get` / `content_item_list` / `content_item_update` /
   `engagement_collect` / `engagement_list` / `metrics_collect` / `metrics_query`。
   全部**仅本地 stdio 面**（依赖平台登录态与本地台账 → 进 `HOSTED_EXCLUDED`，hosted 面仍 23 工具）。
5. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED`、`mcp-server/tool-surface.json`
   新增 `content-loop`（level=internal）组、`tests/test_hosted_surface.py` 的 STDIO 清单与计数同步。
6. **测试与夹具（真实平台返回形状）**：
   `tests/test_content_loop_schema.py`、`test_content_loop_ledger.py`、`test_content_loop_adapters.py`、
   `test_content_loop_collect.py`、`test_content_loop_tools.py`；
   `tests/fixtures/comments_{xiaohongshu,douyin}.json`、`metrics_{xiaohongshu,douyin}.json`。

## Capabilities

### New Capabilities

- `content-ledger`: content_item 台账对象、状态机与读写工具（content_item_create/get/list/update），
  以及与既有 `assets.slug` / `distribution` 的按 slug 关联读。
- `engagement-collection`: 评论归一化（小红书 / 抖音适配器）、幂等落 `comment_threads`、查询
  （engagement_collect / engagement_list）。
- `metrics-collection`: 指标快照归一化、按天 upsert 落 `metrics_snapshots`、失败不写假 0、查询
  （metrics_collect / metrics_query）。

### Modified Capabilities

- `unified-mcp-interface`: 本地 stdio 工具面从 30 个增至 38 个（+8 个 content_loop / engagement /
  metrics 本地工具），hosted 面保持 23 个不变；`tool-surface.json` 新增 internal 组。

## Impact

- 改：`mcp-server/mcp_server/db/database.py`、`mcp-server/mcp_server/main.py`、
  `mcp-server/tool-surface.json`、`mcp-server/tests/test_hosted_surface.py`
- 新：`mcp-server/mcp_server/content_loop/{__init__,state,store,adapters,collect}.py`、
  `mcp-server/mcp_server/tools/content_loop.py`、`mcp-server/tests/test_content_loop_*.py`、
  `mcp-server/tests/fixtures/*.json`、`product-blueprints/caas-video-loop.yaml`
- 不改：`publish_*` 六个发布工具与确认闸、渲染面、`assets`/`distribution` 既有行与读法；
  hosted 工具面（仍 23 个）。
- 依赖：无新依赖（纯 stdlib + 既有 sqlite 层）。验收命令在本 worktree（`cwd`）下跑
  `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/...`（venv 已在工作树内建好，`.gitignore` 已忽略）。

## Non-Goals

- 不做平台真实抓取（浏览器自动化 / 登录态 / 反爬）——本 change 只做「payload → 归一化 → 落库」
  的确定性半边；真实 fetcher（小红书 / 抖音）是下一个 change（依赖 fd-vaas-login 登录态，env-gated）。
- 不做归因 v0 / lessons（us-cvl-lessons-feedback，下一个 change `add-video-content-attribution`）。
- 不做评论回复（草稿 / 审核队列 / 发送 / reply-policy）与审片闸（us-cvl-reply-policy / us-cvl-review-gate）。
- 不做剪辑环（EDL / ffmpeg）与团队编制（video-studio-fleet）。
- 不改 `distribution` / `assets` 表结构，不改 `publish.mjs` 确认闸。

## Stories

- `us-cvl-content-item-ledger`（caas-video-loop v1）：一条内容只有一个对象 —— content_item 台账与状态机；
  本 change 落 DDL、状态机、content_item_* 四工具与「按 slug 带出 distributions」的读面。
- `us-cvl-engagement-collect`（caas-video-loop v1）：评论采集只读面 —— engagement_collect / engagement_list，
  小红书 / 抖音适配器归一化 + 幂等 upsert + 坏 payload 结构化失败。
- `us-cvl-metrics-snapshot`（caas-video-loop v1）：指标快照 —— metrics_collect / metrics_query，
  按天 upsert、失败写 error 不写假 0。