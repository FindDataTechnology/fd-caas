# Tasks: add-video-sync-cadence

- [x] 1.1 `db/database.py` 新增 `sync_runs` 表与时间索引；`content_loop/sync.py` 每次运行写记录、`fetch_disabled` 留痕、`if_due_hours` 1..168 去重、`list_sync_runs(limit)` 历史与失败摘要
- [x] 1.2 `tools/content_loop.py`：`content_sync` 增加 `if_due_hours`，新增 `content_sync_history`；`main.py` 注册（CANONICAL_TOOLS / HOSTED_EXCLUDED）；`tool-surface.json` 登记（stdio 58 → 59，hosted 23）
- [x] 1.3 新增 `content_loop/daily_sync.py` CLI 模块与 `scripts/content_sync_daily.py` 可执行包装（JSON 输出 + 退出码 + trigger=cli）
- [x] 2.1 `console_server.py` 新增 `GET /api/content/sync/history` 只读路由（limit 校验、POST 405）；`POST /api/content/sync` 改走 `sync_published(..., trigger="console")`
- [x] 2.2 `templates/console/index.html` 新增「同步记录」卡片（trigger 标签/状态 chip/计数/过滤/跳过平台/失败摘要），纳入 `loadAll()`
- [x] 3.1 更新工具面数量与控制台测试断言；补 sync_runs/历史/去重/CLI/控制台历史测试
- [x] 3.2 新增故事探针 `story_probe_sync_cadence.py`（3 场景）
- [x] 4.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v16，新增 `us-cvl-sync-cadence`
- [x] 5.1 浏览器实跑「采集全部」并截图；全量 pytest、探针、蓝图机检、openspec validate --strict / --specs --strict
