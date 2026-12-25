---
lane: deep
stories: [us-cvl-fleet-cadence]
---

# Proposal: add-video-fleet-cadence

## Why

蓝图 `caas-video-loop` 的 `us-cvl-fleet-cadence`（7 岗按日节奏自动交接）到 2026-12-26 为止只完成了
「团队包上架」这一步：`video-studio-roles`（`RrFgtQunCVzOemf4np5AWQ` v1）与 `video-studio-fleet`
（`C6OQ8iJdICGH9dC9uBv0EQ` v1）已在 facet 市场在架，模板里有 7 个 members（各自 cron / kpiSlots）、
`_governance.gate_roles=["video-reviewer"]`、6 条 handoff 边与 9 个 KPI slot。但**没有任何可执行面**回答
运营者每天要问的两个问题：

1. **团队编制是否还成立**：7 岗、handoff 边、唯一闸位、错峰 ≥30 分钟、9 个 KPI slot 全覆盖——这些约束只在
   fleet-packs 的模板/上架时校验过，运行时（fd-caas 侧）没有一份可被工具与探针复用的契约，更没有 CLI/工具能
   一键复核（acc-cvl-fleet-1）。
2. **今天这 7 岗各自交了什么数**：M1–M9 的写面把数据落进 `content_items` / `assets` / `distribution` /
   `comment_threads` / `comment_messages` / `reply_log` / `metrics_snapshots` / `content_notes`，但没有任何
   读面把「某一自然日（CST）」的 9 个 KPI slot 聚合出来；board 卡只能靠各岗自报，缺数据时 0 与「不知道」
   也分不开（acc-cvl-fleet-2）。

本 change 是 decision_program 的第 10 个里程碑（M10，舰队日节奏面）：在 fd-caas 落 **只读的 cadence 面**
（契约复核 + 日 board），让 `us-cvl-fleet-cadence` 的 2 条验收有可跑、可探针复现的判据。

不做的事：不改 fleet-packs 既有模板（已上架 v1，packId 冻结）；不新增表（读时投影零迁移）；不真正触发
fleet 调度（cron 触发在 facet fleet 运行面）；不做跨日趋势/图表（facet 视图后续）；不写任何表。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/cadence.py`**：
   - 常量：`CADENCE_VERSION = 1`、`FLEET_PACK_ID = "C6OQ8iJdICGH9dC9uBv0EQ"`、
     `ROLES_PACK_ID = "RrFgtQunCVzOemf4np5AWQ"`、`GATE_ROLES = ("video-reviewer",)`、
     `MIN_CRON_GAP_MINUTES = 30`、`DAY_TZ_OFFSET_HOURS = 8`；
     `KPI_SLOTS`（9 个：key / label / role / unit 有序表）、`MEMBERS`（7 岗：ref / preset / title / cron）、
     `HANDOFF_EDGES`（6 条：analyst→scout→writer→producer→reviewer→publisher→engager）。
   - `cron_times(member_or_cron) -> list[int]`：解析 5 段式 `M H[,H...] * * *`（CST），返回当天分钟数升序；
     非法 → `ValueError("invalid_cron")`。
   - `validate_cadence_contract(contract=None) -> dict`：对（默认内置）契约做 7 项复核——7 个 member 且
     ref 集合与 `MEMBERS` 一致、9 个 KPI slot 全覆盖且无重复、`gate_roles == ["video-reviewer"]`、
     handoff 边与 `HANDOFF_EDGES` 一致且成单链、cron 解析后相邻间隔 ≥30 分钟、preset 指向
     `video-studio-roles`、fleet packId 与 roles packId 为已上架值；返回
     `{ok, errors, members, handoff_edges, gate_roles, kpi_slots, min_cron_gap_minutes, pack_ids}`。
   - `normalize_day(day=None, now=None) -> str`：`YYYY-MM-DD`（CST，UTC+8 固定偏移）；`None` 取 now 的 CST
     日；非法 → `ValueError("invalid_day")`。
   - `build_cadence_board(day=None, now=None) -> dict`：`{day, window, members, gate_roles, slots, counts}`；
     `slots` 9 条按 `KPI_SLOTS` 顺序，每条 `{key, label, role, unit, value, status, display}`；
     `status ∈ {"ok","no_data"}`：**该槽位的数据源表整个为空（一条记录都没有）→ `status="no_data"`、
     `value=None`、`display="无数据"`**；数据源有数据但窗口内 0 条 → `value=0`、`status="ok"`。
     时间戳可能混用 ISO-with-offset 与 SQLite naive（视为 UTC），统一解析成 epoch 后按 CST 日窗过滤；
     坏时间戳跳过不抛错。
2. **本地 MCP 工具面 +2（`mcp-server/mcp_server/tools/content_loop.py`）**：
   - `fleet_cadence_contract()` → `{ok:true, **validate_cadence_contract()}`；
   - `fleet_cadence_board(day=None)` → `{ok:true, **build_cadence_board(day=day)}`；非法 day →
     `{ok:false, error:"invalid_day"}`。
   两个工具只读、仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 51 → 53，在 M9 之后）。
3. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED` 加 2 个工具；`mcp-server/tool-surface.json`
   的 `content-loop` 组加它们；`tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（51 → 53）。
4. **测试**：
   - `tests/test_content_loop_cadence.py`：契约复核（合法 / 缺岗 / 多闸位 / cron 间距 <30 / 缺槽位 / 断链各
     一例）、`cron_times` 解析（含 `0 13,19 * * *`）、`normalize_day`（None/合法/非法）、空库九槽全
     `no_data`（`value is None` 且 `display=="无数据"`，**不是 0**）、有数据日窗口聚合（九槽值正确 + 其他日
     不串入 + 混合时间格式 + CST 跨日边界）、部分数据源有数据时的 0 与 no_data 区分。
   - `tests/test_content_loop_cadence_tool.py`：工具层（走真 sqlite 夹具，读 `get_connection()` 同一库）、
     非法 day、只读（调用前后各表行数不变）、注册与计数 53。
5. **故事探针**：`mcp-server/scripts/story_probe_fleet_cadence.py`（卡 1.3，终端 implement 卡）承接
   `acc-cvl-fleet-1` / `acc-cvl-fleet-2` 两条场景证据（临时 `VAAS_DB_PATH` + 真实工具路径）。

## 里程碑

decision_program 第 10 个里程碑（M10，舰队日节奏面），叠在 M9（`drive/add-video-loop-replay` @ `8bf4f56`）之上。
至此 `caas-video-loop` 蓝图 10 条故事全部 `ready` 并各自挂 change（M1–M10）。