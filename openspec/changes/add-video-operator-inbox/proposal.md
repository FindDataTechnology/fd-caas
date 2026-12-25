---
lane: deep
stories: [us-cvl-operator-inbox]
---

# Proposal: add-video-operator-inbox

## Why

蓝图 `caas-video-loop` 的运营者角色 `r-operator` 要的是「每天只看两个闸和一张看板」，但 M1–M7 立好之后
（全部待派发），「今天等我拍板什么」这件事仍然散在两个单对象列表里：

- 待审片 = `content_item_list(status="produced")`（M1）；
- 待确认发布 = `content_item_list(status="reviewed")`（M1）；
- 待审回复草稿 = `engagement_list(status="pending_review")`（M6）；
- 升级给人的高意向 = `engagement_list(status="escalated")`（M6 `engagement_record`）。

运营者要记住四个过滤条件、翻四次列表，才能拼出「今天的闸口待办」；没有一张把四组放在一起、带计数、
带审批所需字段（审片看 slug/title，回复看作者原话 + 待发草稿 + 是否高意向）的只读清单。
本 change 新增第 9 条故事 `us-cvl-operator-inbox`（蓝图 v7），并用 **1 个只读工具 `inbox_list`** 落成。

不做的事：不新建待办表（待办是既有状态的投影，落表会漂移）；不做自动审批/自动判定；不改 M1/M6/M7
既有工具的返回结构与行为；不画网页/看板（后续 facet 视图）。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/inbox.py`**：
   - 常量 `INBOX_VERSION = 1`、`BUCKETS = ("review","confirm","reply","escalated")`、`DEFAULT_LIMIT = 20`、
     `MIN_LIMIT = 1`、`MAX_LIMIT = 100`、`DEFAULT_LEAD_CATEGORIES = ("intent","consult")`；
   - `normalize_limit(limit)`：非 int / bool / 越界 → `ValueError("invalid_limit")`；
   - `lead_categories()`：读 M6 `reply.load_policy()` 的 `lead_categories`，任何异常回落默认值；
   - `build_inbox(limit=20) -> dict`：`{counts:{review,confirm,reply,escalated}, review:[...], confirm:[...],
     reply:[...], escalated:[...]}`；
     - `review`：content_item `status='produced'`，字段 `id/slug/title/status/updated_at`，按 `updated_at DESC, id ASC`；
     - `confirm`：content_item `status='reviewed'`，字段同上；
     - `reply`：comment_thread `status='pending_review'`，LEFT JOIN 该线程最新一条 `direction='out' AND
       sent_at IS NULL` 的草稿 → `thread_id/content_item_id/platform/author/text/category/sentiment/last_seen_at/
       message_id/draft_text/drafted_by/lead`；
     - `escalated`：comment_thread `status='escalated'`，字段 `thread_id/content_item_id/platform/author/text/
       category/sentiment/last_seen_at`；
     - `counts` 是四组**全量** COUNT（不受 limit 截断）；各列表最多 limit 条。
2. **本地 MCP 工具 +1（`mcp-server/mcp_server/tools/content_loop.py`）**：
   `inbox_list(limit=20) -> dict` 薄封装：非法 limit（`ValueError("invalid_limit")`）→
   `{ok:false, error:"invalid_limit", allowed:"1..100"}`；成功 → `{ok:true, generated_at, limit, counts, ...四组}`。
   只读：不写任何表（连 `reply_log` 也不写）。仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 50）。
3. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED` 加 `inbox_list`；
   `mcp-server/tool-surface.json` 的 `content-loop` 组加 `inbox_list`；
   `tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（49 → 50）。
4. **测试**：
   - `tests/test_content_loop_inbox.py`（模块层，tmp sqlite + SQL 夹具）：四组过滤/排序/字段、counts 全量、
     limit 截断、草稿取「最新未发送」、无草稿为 None、lead 判定与策略回落、`normalize_limit` 各非法值。
   - `tests/test_content_loop_inbox_tool.py`（工具层，走 M1/M6/M7 真工具造夹具）：空库全 0、非法 limit
     结构化失败、只读（所有表前后行数快照相等）、注册与计数 50。
5. **故事探针**：`mcp-server/scripts/story_probe_operator_inbox.py`（卡 1.3，终端 implement 卡）承接
   `acc-cvl-inbox-1` / `acc-cvl-inbox-2` 两条场景证据（真实工具路径 + 假 transport）。

## 里程碑

decision_program 第 8 个里程碑（M8，闸口待办读面），叠在 M7（`drive/add-video-review-gate` @ `1f1f589`）之上。
蓝图剩余：`us-cvl-fleet-cadence`（draft，等 `video-studio-fleet` manifest 上架拿到 packId 后再立）。