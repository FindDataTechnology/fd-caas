# Design: add-video-sync-cadence

## 分层与数据流

```
content_sync(content_item_id?, platform?, limit=20, comments=True, metrics=True, if_due_hours?)
  └─ sync.sync_published(..., if_due_hours, trigger="tool")                 [content_loop/sync.py]
       ├─ 校验参数（limit 1..100、kinds、platform、if_due_hours 1..168）
       ├─ unknown_platform / not_found 前置返回（不写 run）
       ├─ if_due_hours 命中 → 查最近一次「全量运行」行（无过滤、comments=1、metrics=1）
       │     干净成功且 finished_at 在 N 小时内 → {ok:true, not_due:true, reason:"already_synced", ...}
       │     不触网、不写新行
       ├─ fetch_disabled → 写一行 sync_runs(ok=0, error="fetch_disabled", targets=0)
       └─ 正常执行 → 写一行 sync_runs（trigger=tool，计数/过滤/totals/results JSON）→ 结果附 run_id

content_sync_history(limit=20) → sync.list_sync_runs(limit)                [tools/content_loop.py]
  └─ sync_runs 倒序 LIMIT n，返回 {ok, version, generated_at, total, count, latest, runs}
       每个 run：id/started_at/finished_at/trigger/ok/error、filter{content_item_id,platform}、
       limit、comments/metrics、targets/succeeded/failed/skipped、skipped_platforms、totals、
       failures[{slug,content_item_id,platform,url,skipped,errors}]

CLI: python -m mcp_server.content_loop.daily_sync | scripts/content_sync_daily.py
  → argparse（--db --item --platform --limit --comments/--no-comments --metrics/--no-metrics --if-due-hours）
  → database.init_schema() → sync_published(..., trigger="cli") → stdout JSON；ok 退出 0 否则 1

console GET /api/content/sync/history?limit=  → sync.list_sync_runs(limit)；非法 limit 400 invalid_limit；POST 405
console POST /api/content/sync               → sync_published(..., trigger="console")
页面「同步记录」section                    → loadSyncHistory() 随 loadAll() 刷新，展示 trigger 标签/状态/计数/失败摘要
```

## 关键决策

1. **运行记录落 SQLite `sync_runs`，而不是日志文件**：与 `vaas.db` 同库便于控制台/工具/CLI 直接读、
   无需约定日志格式；沿用 fd-caas console/ledger 的既有 sqlite 存储例外（`VAAS_DB_PATH`）。
2. **写 run 失败不阻断同步**：`_record_run` 对 schema 缺失/DB 异常吞掉并返回 None；同步结果仍是主结果，
   不让旁路观测把抓取搞挂。读侧 `list_sync_runs` 表缺失时返回空历史而非报错。
3. **`if_due_hours` 只认「最近一次全量运行」**：过滤同步（按 item/platform、关评论或关指标）不能代表
   全量已同步，否则会漏抓其它平台；若最近一次全量运行失败/有跳过，则允许下一轮重试，避免被更早的
   成功记录挡住。窗口用 `finished_at` UTC 时间比较，非法参数（bool、非 int、<1、>168）返回
   `invalid_if_due_hours` 且不触网不记行。
4. **`unknown_platform` / `not_found` 不写 run**：这是调用方参数错误，不是一次同步运行；而
   `fetch_disabled` 是「运行被开关挡下」，写一行 `ok=0` 留痕便于控制台/历史看出开关未开。
5. **trigger 四值**：`tool`（MCP 工具）、`console`（控制台按钮）、`cli`（日节奏脚本）、`fleet`（保留
   给舰队岗位直调；当前未产生，模板已给标签）。控制台 POST 直接调 `sync_core.sync_published`，
   避免再绕一层工具函数导致 trigger 丢失。
6. **失败摘要由 `results` 反推**：`failures` 只列目标级有错误的（comments 或 metrics 任一 failed，
   或整条 skipped），errors 用 `comments:<error>` / `metrics:<error>` / `skipped:<error>` 表示；
   全部成功时为空数组，前端无需解析 `results` 大对象。
7. **CLI 默认全量 + `--if-due-hours` 可选**：舰队 cron 可直接写
   `content_sync_daily.py --if-due-hours 6`；退出码 0 覆盖 `ok=true`（含 `not_due` 跳过），1 覆盖参数错/
   抓取关闭/异常，stdout 永远一行 JSON 便于 cron/agent 解析。
8. **控制台历史只读**：GET 不要求令牌（与控制台其它读面一致），路由加入 `_READ_EXACT`；对 history
   发 POST 走统一只读路由的 405。模板仍零外链（`http://` / `https://` 不出现）。

## 测试策略

- `test_content_loop_sync.py`：run 记录与 history 字段/失败摘要/倒序/非法 limit；`fetch_disabled` 留痕；
  `if_due_hours` 非法参数、窗口内跳过、过滤运行不冒充全量、最近全量失败后允许重试、窗口过期重新执行；
  CLI `daily_sync.main` 输出/退出码/trigger。
- `test_content_loop_console_server.py`：`GET /api/content/sync/history` 缺省/limit/非法 400/POST 405，
  console 触发 trigger=="console"，模板「同步记录」与路径。
- `test_content_loop_console.py`：模板守卫加「同步记录」与 `/api/content/sync/history`（仍零外链）。
- `test_hosted_surface.py` / `test_mcp_server.py` / `test_content_loop_cadence_tool.py` / `test_content_loop_sync.py`：
  stdio 59 / hosted 23 / content-loop 29。
- 故事探针 `story_probe_sync_cadence.py`：3 场景（运行记录+失败摘要+disabled 留痕；if_due 去重与全量判定；
  CLI+控制台历史+子进程 disabled 退出码）。
- 浏览器实跑：起本地控制台（演示库 + 假 transport + VAAS_PLATFORM_FETCH=1），点「采集全部」验证提示与
  「同步记录」卡片出现运行行并截图。
