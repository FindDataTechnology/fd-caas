# Tasks: add-video-metrics-ontology

- [x] 1.1 知验台 `data-ontology` 模板 v4 + `video-metrics` 子域种子、注册/发布脚本与测试
- [x] 1.2 fd-caas `content_loop/ontology.py`、`ontology_snapshot.json`、`scripts/sync_content_ontology.py`
- [x] 1.3 `metrics.py` 改由本体快照生成 `METRIC_DEFS`，字典/体检/趋势带 `ontology` 元数据与 `ontology_ref`
- [x] 1.4 `weekly_report.py` JSON 与 Markdown 带口径发布版本与 digest
- [x] 2.1 `console_server.py` 新增 `GET /api/content/ontology`；`index.html` 新增指标本体区块与口径提示
- [x] 3.1 新增 `test_content_loop_ontology.py`；回归指标/周报/控制台测试
- [x] 3.2 浏览器实测控制台本体区块并截图（真实快照、空库、无演示数据）
- [x] 4.1 文档 `docs/content-metrics-ontology.md`、openspec validate
