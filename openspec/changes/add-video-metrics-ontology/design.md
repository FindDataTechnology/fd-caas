# Design: add-video-metrics-ontology

- 知验台是唯一语义真源：`data-ontology` 模板 v4 增 `metric` 闭集结构；`video-metrics` 作为
  `data-ontology` 子域，复用 `dataset-entity-declaration` ruler 并通过 `distribution.publish_domain` 发布。
- fd-caas 随仓携带经校验的发布快照 `ontology_snapshot.json`（含 digest 与 publication_version）。
  运行时 `ontology.py` 校验：domain=video-metrics、template=data-ontology、64 位 digest、24 metric 必需
  attrs、layer 概念存在。`VAAS_ONTOLOGY_SNAPSHOT` 可覆盖快照路径，缺失/损坏 fail-closed。
- `sync_snapshot(url, token)`：`GET` 知验台 distribution 接口（`X-Consumer-Token`），先校验再 `os.replace`
  原子替换；失败不改旧文件。
- 工具面不变：`metric_dictionary` / `metrics_scorecard` / `metrics_trend` / `metrics_weekly_report` 返回增加
  `ontology` 元数据与每指标 `ontology_ref`；控制台 `/api/content/ontology` 只读。
