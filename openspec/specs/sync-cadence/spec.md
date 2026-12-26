# sync-cadence Specification

## Purpose
记录每次已发布内容同步的运行（sync_runs）并提供按需去重与查询：每次同步都留痕，支持按最近一次
全量成功在窗口内跳过，提供历史/失败摘要读面与可被舰队 cron 直接调用的 CLI 入口。

## Requirements

### Requirement: 同步运行记录与历史读面

系统 SHALL 在 `platform_health` 之后新增 `sync_runs` 表；每次 `content_sync` 执行（含
`fetch_disabled`）MUST 写一条运行记录（trigger、ok/error、过滤条件、limit、评论/指标开关、
targets/succeeded/failed/skipped、skipped_platforms/totals/results）。`content_sync_history(limit=20)`
MUST 返回最近运行倒序、`total` 与 `latest`，并为每个 run 计算过滤条件、计数与失败摘要
`failures[{slug,content_item_id,platform,url,skipped,errors}]`；`limit` MUST 为 1..100 整数，否则返回
`ok=false error=="invalid_limit"`。前置参数错（`unknown_platform` / `not_found`）MUST NOT 写运行记录。

#### Scenario: 运行记录与失败摘要

- **WHEN** 对一条带小红书分发的 published 内容调 `content_sync(limit=3)`，再调 `content_sync_history(limit=5)`
  与非法 limit（0 / 101 / True / "5"）；关闭 `VAAS_PLATFORM_FETCH` 再调 `content_sync()` 与 history；
  另起一库让 metrics 抛错再同步并查 history
- **THEN** 首次返回带 `run_id`，`sync_runs` 一行 `trigger=="tool"`、`ok=1`、`targets=1`、`succeeded=1`、
  `failed=0`、`skipped=0`、`limit_n=3`；history `total=1`、`latest.id==run_id`、`filter` 全空、`failures=[]`；
  非法 limit 返回 `invalid_limit`；disabled 写一行 `ok=0 error="fetch_disabled" targets=0` 且 history 倒序在前；
  部分失败批次 `failed=1` 时 `failures[0]` 含 slug、平台、`skipped=false` 与 `metrics:` 开头错误

### Requirement: 按需同步去重 if_due_hours

`content_sync(..., if_due_hours=N)` SHALL 校验 `if_due_hours` 为 1..168 的整数（bool/其它类型/越界 →
`invalid_if_due_hours` 且不触网不记行）。仅当最近一次全量运行（无 item/platform 过滤、comments 与 metrics
都开）`ok=1`、`error IS NULL`、`failed=0`、`skipped=0`、`targets>0` 且 `finished_at` 在 N 小时内时，
MUST 返回 `{ok:true, not_due:true, reason:"already_synced", last_run_id, last_run_at, if_due_hours}` 且
不触网、不写新运行行；过滤运行 MUST NOT 冒充全量成功，最近一次全量为失败/跳过时 MUST 允许重试。

#### Scenario: 窗口内跳过、失败重试与窗口过期

- **WHEN** 先用非法 `if_due_hours`（0 / 169 / True / "6"）调 `content_sync`；全量成功一次后调
  `content_sync(if_due_hours=6)`；做一次过滤同步再调 `if_due_hours=6`；让全量 metrics 失败一次后再调
  `if_due_hours=6`；把最近全量成功时间改到 2026-12-20 后再调 `if_due_hours=6`
- **THEN** 非法参数均 `ok=false error="invalid_if_due_hours"` 且零触网零记行；窗口内返回 `not_due=true`、
  `reason=="already_synced"`、`last_run_id` 为首次全量 run 且不触网不记行；过滤成功不顶替全量，仍 `not_due`
  且 `last_run_id` 仍是首次全量；全量失败后 `if_due` 允许重试成功并落新行；窗口过期后重新执行并记新行

### Requirement: 同步日节奏 CLI

系统 SHALL 提供 `mcp_server.content_loop.daily_sync` 模块与可执行脚本 `mcp-server/scripts/content_sync_daily.py`：
接受 `--db --item --platform --limit --comments/--no-comments --metrics/--no-metrics --if-due-hours`，
调用 `sync_published(..., trigger="cli")`，向 stdout 打印一行 JSON；`ok=true`（含 `not_due`）退出码 MUST 为 0，
否则 MUST 为 1；抓取开关关闭时 MUST 写 `trigger="cli"` 的 `fetch_disabled` 运行行。

#### Scenario: CLI 输出、退出码与留痕

- **WHEN** 用 `daily_sync.main(["--db", ..., "--if-due-hours", "6"])` 跑两次；再用真子进程带
  `VAAS_PLATFORM_FETCH=0` 跑 `scripts/content_sync_daily.py --db ...`
- **THEN** 首次退出码 0、stdout JSON `ok=true targets=1 succeeded=1` 且 `sync_runs` 一行 `trigger=="cli"`、
  `ok=1`、`limit_n=20`；第二次退出码 0 且返回 `not_due=true`、不触网不记新行；disabled 子进程退出码 1、
  stdout JSON `ok=false error=="fetch_disabled"` 且写一行 `trigger=="cli" ok=0` 的 disabled 运行
