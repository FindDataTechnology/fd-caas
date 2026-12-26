# 视频指标本体（消费知验台发布版本）

视频内容指标的唯一语义真源是知验台（Zhiyantai）`data-ontology` 模板下的 `video-metrics` 域；fd-caas 不再在
代码里硬编码指标定义。

## fd-caas 侧读路径

- `mcp-server/mcp_server/content_loop/ontology_snapshot.json`：知验台 `distribution` 拉取快照
  （`domain`、`template_name/version`、`publication_version`、`digest`、`entities`、`relationships`）。
- `content_loop/ontology.py`：加载并校验快照（domain=`video-metrics`、template=`data-ontology`、64 位
  digest、24 个 metric 的必需 attrs、layer 概念存在），提供 `publication_meta()` / `metric_defs()` /
  `document()` / `sync_snapshot()`。
- `content_loop/metrics.py`：`METRIC_DEFS = ontology.metric_defs()`；`metric_dictionary()`、`build_scorecard()`、
  `build_trend()` 顶层带 `ontology` 元数据，scorecard 行带 `metric_id`、`ontology_ref`、`formula`。
- `content_loop/weekly_report.py`：周报 JSON 顶层带 `ontology`，Markdown 顶部写明口径发布版本与 digest。
- 控制台：`GET /api/content/ontology`（只读）；首页「指标本体（知验台）」区块展示发布版本、digest、
  分层与每项指标定义/公式/来源/边界；「指标体系体检」标题展示口径发布版本。

## 更新发布版本

1. 在知验台修改并发布 `video-metrics`（`python scripts/register_video_metrics_ontology.py`）。
2. 拉取快照覆盖 `ontology_snapshot.json`：
   ```bash
   ZHIYANTAI_ONTOLOGY_TOKEN=... python mcp-server/scripts/sync_content_ontology.py \
     --url https://zhiyantai.finddatatech.cloud/api/v1/distribution/video-metrics/ontology
   ```
   脚本先校验再原子替换；校验失败不会修改旧快照。
3. 跑 `PYTHONPATH=mcp-server python -m pytest -q mcp-server/tests/test_content_loop_ontology.py` 与内容链路测试。

## 边界（不粉饰）

- 指标定义来自知验台发布快照；`data_source_verified_at` 目前仍为 `null`，平台真实抓取未实测。
- `trust_levels` 规定平台值只认 `fetch:<platform>` / `manual:*`；`excluded_sources` 排除 `demo:*`、`seed:*`。
  本体层的约束不等于代码已经强制隔离演示数据——来源分级过滤仍需后续实现。
