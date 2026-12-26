# Tasks: add-video-metrics-trend

- [x] 1.1 `content_loop/metrics.py` 新增 `build_trend(weeks=4, anchor=None, now=None)`（多周汇总、平台状态、告警数与 delta、参数校验）
- [x] 1.2 `tools/content_loop.py` 新增 `metrics_trend(weeks=4, anchor=None)`；`main.py` 注册；`tool-surface.json` 登记（stdio 60 → 61，content-loop 30 → 31，hosted 23）
- [x] 2.1 `console_server.py` 新增只读 `GET /api/content/trend`（weeks 校验 400、anchor 400、POST 405、纳入 `_READ_EXACT`）
- [x] 2.2 `templates/console/index.html` 新增「多周指标趋势」区块与周次切换控件（weekly/scorecard/trend 共用 anchor），纳入 `loadAll()`
- [x] 3.1 更新工具面数量与控制台测试断言；补 trend 单测、工具测试、控制台路由测试
- [x] 3.2 新增故事探针 `story_probe_metrics_trend.py`（3 场景）
- [x] 4.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v18，新增 `us-cvl-metrics-trend`
- [x] 5.1 浏览器实跑控制台并截图（含周次切换）；全量 pytest、探针、蓝图机检、openspec validate --strict / --specs --strict