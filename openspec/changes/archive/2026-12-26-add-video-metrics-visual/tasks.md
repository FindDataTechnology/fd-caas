# Tasks: add-video-metrics-visual

- [x] 1.1 `content_loop/metrics.py` 新增 `_trend_series(entries, all_platforms)` 并在 `build_trend` 返回 `series`（weeks 序列 + 平台维度对比）
- [x] 1.2 `templates/console/index.html` 新增平台互动率折线图 / 每周需关注告警数柱状图（Canvas 2D）与「平台维度对比」表，`renderTrend` 渲染 `series`
- [x] 2.1 `test_content_loop_metrics.py` 补空库 / 双平台 / 单周 series 断言；控制台模板与接口测试补 series 与 Canvas 容器守卫
- [x] 3.1 新增故事探针 `story_probe_metrics_visual.py`（3 场景）
- [x] 4.1 蓝图 `product-blueprints/caas-video-loop.yaml` 升 v19，新增 `us-cvl-metrics-visual`
- [x] 5.1 全量 pytest、探针、蓝图机检、openspec validate --strict / --specs --strict；浏览器截图
