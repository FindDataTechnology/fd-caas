# Tasks: add-video-metrics-scorecard

- [x] 1.1 `content_loop/metrics.py` 新增 `build_scorecard(anchor=None, now=None)`（24 指标四层汇总、效果层平台基线判定、attention/counts）
- [x] 1.2 `tools/content_loop.py` 新增 `metrics_scorecard`；`main.py` 注册（CANONICAL_TOOLS / HOSTED_EXCLUDED）；`tool-surface.json` 登记（stdio 59 → 60，content-loop 29 → 30，hosted 23）
- [x] 2.1 `console_server.py` 新增只读 `GET /api/content/scorecard`（anchor 校验 400、POST 405、纳入 `_READ_EXACT`）
- [x] 2.2 `templates/console/index.html` 新增「指标体系体检」区块（状态计数/需要关注/四层指标卡片，效果层平台明细），纳入 `loadAll()`
- [x] 3.1 更新工具面数量与控制台测试断言；补 scorecard 单测、工具测试、控制台路由测试
- [x] 3.2 新增故事探针 `story_probe_metrics_scorecard.py`（3 场景）
- [x] 4.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v17，新增 `us-cvl-metrics-scorecard`
- [x] 5.1 浏览器实跑控制台并截图；全量 pytest、探针、蓝图机检、openspec validate --strict / --specs --strict
