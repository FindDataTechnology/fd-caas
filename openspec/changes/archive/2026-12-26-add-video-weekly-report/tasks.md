# Tasks: add-video-weekly-report

- [x] 1.1 `content_loop/weekly_report.py` 新建（`build_weekly_report` / `generate_weekly_report` / `list_weekly_reports` / `default_report_anchor` / Markdown 渲染 / CLI `main`）
- [x] 1.2 `db/database.py` 新增 `weekly_reports` 表与 `(week_start, id)` 索引
- [x] 1.3 `tools/content_loop.py` 新增 `metrics_weekly_report(anchor=None, weeks=4)`；`main.py` 三处注册；`tool-surface.json` 登记（stdio 61 → 62，content-loop 31 → 32，hosted 23）；`scripts/content_weekly_report.py` 新增
- [x] 2.1 `console_server.py` 新增只读 `GET /api/content/reports?limit=` 与写路由 `POST /api/content/reports/generate`（令牌门、参数校验、400/405）
- [x] 2.2 `templates/console/index.html` 新增「周报」区块（生成周报按钮、最新周报 Markdown、历史列表）并纳入 `loadAll()`
- [x] 3.1 新增 `test_content_loop_weekly_report.py`；控制台模板与路由测试补周报断言；工具面计数 62/32 更新
- [x] 3.2 新增故事探针 `story_probe_weekly_report.py`（3 场景）
- [x] 4.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v20，新增 `us-cvl-weekly-report`
- [x] 5.1 全量 pytest、探针、蓝图机检、openspec validate --strict / --specs --strict；浏览器截图
