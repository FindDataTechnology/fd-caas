---
lane: deep
stories: [us-cvl-loop-replay]
---

# Proposal: add-video-loop-replay

## Why

方案《视频解决方案深度优化方案》§6 P1 的验收之一是「选题→成片→发布→评论→归因 全链在台账可回放」；
蓝图 `caas-video-loop` 的 lead criterion 也要求「任一 content_item id 能回答：这条内容现在到哪、发到哪、
评论说了什么、学到了什么」。

M1–M8 立好之后（全部待派发），这条链的数据**都在**（`content_items.review` / `distribution` /
`comment_threads` / `comment_messages` / `metrics_snapshots` / `content_notes`），但没有一个「一屏回放」的读面：
要拼出时间线，调用方得分别调 `content_item_get`、`engagement_list`、`metrics_query`、`lessons_list`
四次，再自己按时间排序、对齐 thread/回复/快照/lesson。本 change 新增第 10 条故事 `us-cvl-loop-replay`
（蓝图 v8），用 **1 个只读工具 `content_item_timeline`** 把全链事件拼成一屏。

不做的事：不落事件表（读时投影，零迁移）；不改 M1–M8 既有工具行为；`direction='in'` 的 comment_messages
与 `reply_log` 审计行不进回放；不做跨 item 看板（后续 facet 视图）。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/replay.py`**：
   - 常量 `EVENT_TYPES = ("created","review","distribution","comment","reply","metrics","note")`、
     `REPLAY_VERSION = 1`、`DEFAULT_LIMIT = 100`、`MIN_LIMIT = 1`、`MAX_LIMIT = 500`；
   - `normalize_limit(limit)`：非 int / bool / 越界 → `ValueError("invalid_limit")`；
   - `_epoch(at)`：ISO / SQLite 两种时间格式归一化为 epoch（naive 视为 UTC，坏值 None）；
   - `build_timeline(item_id_or_slug, limit=100) -> dict`：`item = store.get_item(...)`（无 → `LookupError("not_found")`）
     + 七类事件（见 design 表格；`at=None` 的未发草稿排最后）按时间升序 → `{item, counts, events, limit,
     truncated}`；`counts` 含 `events/comments/replies/distributions/metrics/notes` 六个全量计数；`events`
     最多 limit 条（前 limit 条），`truncated = total > limit`。
2. **本地 MCP 工具 +1（`mcp-server/mcp_server/tools/content_loop.py`）**：
   `content_item_timeline(item_id_or_slug, limit=100)` 薄封装：`LookupError` → `{ok:false, error:"not_found"}`；
   `ValueError("invalid_limit")` → `{ok:false, error:"invalid_limit", allowed:"1..500"}`；成功 → `{ok:true, **data}`。
   只读；仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 51）。
3. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED` 加 `content_item_timeline`；
   `mcp-server/tool-surface.json` 的 `content-loop` 组加它；`tests/test_hosted_surface.py` 的 STDIO 清单与计数
   同步（50 → 51）。
4. **测试**：
   - `tests/test_content_loop_replay.py`（模块层，tmp sqlite + SQL 夹具）：空链只有 created 全 0、全链七类
     事件顺序与字段、混合时间格式归一化排序、limit 截断与 counts 全量、未知 id / slug 定位、坏 payload 不抛错。
   - `tests/test_content_loop_replay_tool.py`（工具层，走 M1/M6/M7 真工具造夹具）：七类事件与 counts、未知 id、
     非法 limit、只读前后各表行数快照相等、注册与计数 51。
5. **故事探针**：`mcp-server/scripts/story_probe_loop_replay.py`（卡 1.3，终端 implement 卡）承接
   `acc-cvl-replay-1` / `acc-cvl-replay-2` 两条场景证据（真实工具路径 + 假 transport）。

## 里程碑

decision_program 第 9 个里程碑（M9，闭环回放面），叠在 M8（`drive/add-video-operator-inbox` @ `4ed00ae`）之上。
蓝图剩余：`us-cvl-fleet-cadence`（draft，等 `video-studio-fleet` manifest 上架拿到 packId 后再立）。