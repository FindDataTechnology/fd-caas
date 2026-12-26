---
lane: deep
stories: [us-cvl-sync-cadence]
---

# Proposal: add-video-sync-cadence

## Why

上一轮 `add-video-content-sync` 让已发布内容可以一键批量抓评论与指标，但 `content_sync` 本身是
无状态的一次性动作：舰队日节奏的 cron 在多个时刻触发时无法知道「最近一次同步是否成功、是否刚同步过」，
重复触发会空耗平台抓取；值守岗位也看不到失败发生在哪条分发、哪条平台，控制台只有「采集全部」按钮却
没有运行记录可回看。把 `content_sync` 接进舰队日节奏需要三件配套能力：运行留痕、按需去重、可被 cron
直接调用的 CLI 入口。

本 change 新增 `sync_runs` 表与 `sync_published(..., if_due_hours=None, trigger=...)`，新增本地工具
`content_sync_history`，新增 `daily_sync.py` / `scripts/content_sync_daily.py` CLI，并在控制台加
`GET /api/content/sync/history` 与首页「同步记录」卡片。

## What Changes

- `db/database.py`：新增 `sync_runs` 表（运行时间、trigger、ok/error、过滤条件、limit、评论/指标开关、
  targets/succeeded/failed/skipped、skipped_platforms/totals/results JSON）与时间索引。
- `content_loop/sync.py`：每次同步（含 `fetch_disabled`）写一条运行记录；新增 `if_due_hours`（1..168）
  在最近一次全量干净成功（无过滤、评论+指标都开、targets>0、failed=0、skipped=0）仍在窗口内时返回
  `{ok:true, not_due:true, reason:"already_synced", last_run_id, last_run_at, if_due_hours}` 且不触网不记新行；
  新增 `list_sync_runs(limit=20)` 返回最近运行、过滤、计数、totals、失败摘要与 skipped_platforms。
- 工具面：`content_sync` 增加 `if_due_hours` 参数；新增本地 stdio 工具 `content_sync_history`；
  `tool-surface.json` 登记；本地 stdio 工具面 58 → 59，hosted 保持 23。
- CLI：`content_loop/daily_sync.py`（`python -m mcp_server.content_loop.daily_sync`）与可执行包装
  `scripts/content_sync_daily.py`，输出 JSON、ok 时退出码 0 否则 1，trigger 记 `cli`。
- 控制台：新增只读 `GET /api/content/sync/history?limit=`（POST 405、非法 limit 400）；`POST /api/content/sync`
  写运行记录时 trigger 记 `console`；首页新增「同步记录」卡片展示触发来源、全部成功/部分完成/未执行、
  计数、跳过平台与失败摘要。
- 单测、故事探针 `story_probe_sync_cadence.py`（3 场景）、蓝图 v16 新增 `us-cvl-sync-cadence`。

## Non-Goals

- 不新增调度器 / daemon 或后台线程：日节奏仍由外部 cron / 舰队岗位触发 CLI 或工具。
- 不修改既有 `content_sync` 返回字段口径（只新增 `run_id`；`not_due` 为按需去重的新短路结果）。
- 不改变评论/指标落库幂等规则、平台短路与适配器逻辑。
- 不补写历史 `comment_threads` / `metrics_snapshots` 的追溯记录：`sync_runs` 从本 change 上线后开始记账。
