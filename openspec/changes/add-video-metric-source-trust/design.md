# Design: add-video-metric-source-trust

## 规则来源

`ontology.source_policy()` 从 `metric_defs()` 聚合：
- `trusted_patterns` = 所有指标 `trust_levels` 去掉 `internal_db`（得到 `fetch:<platform>`、`manual:*`）
- `excluded_patterns` = 所有指标 `excluded_sources`（`demo:*`、`seed:*`）

按快照文件 `(path, mtime_ns, size)` 缓存策略，更新快照后自动失效。

## 判定顺序

1. 空/None → `missing_source`（不可信）。
2. 命中 `excluded_patterns` → `excluded_source`（优先于 trust，避免 demo 借通配混入）。
3. 命中 `trusted_patterns`：
   - `fetch:<platform>`：要求 `source == f"fetch:{row.platform}"`；
   - `manual:*`：`source.startswith("manual:")`；
   - 其他模式按精确匹配。
4. 其余 → `untrusted_source`（fail-closed）。

## 读面接入

- `metrics._window_snapshots` 返回 `(ok, error, valid, rejected)`；`ok/error` 只数可信行，
  `rejected` 只带 id/platform/fetched_at/source/reason 供审计。
- 九槽 `metrics_collected` 只数可信快照；`loop.snapshot_coverage` 只认可信 ok 快照。
- `weekly_review` / `build_scorecard` 顶层 `source_policy` 含 `trusted_patterns`、`excluded_patterns`、
  `window` 与 `baseline` 审计（`included_rows`/`excluded_rows`/`excluded_by_source`/`excluded_reasons`）。
- `build_trend` 每周 entry 带 `source_policy`（窗口审计），顶层带 `excluded_rows_total` 与分周列表。
- `weekly_report` JSON 带 `source_policy`，Markdown 顶部写明来源信任与排除总数。
- `cadence._slot_counts` 只数可信快照；`attribution` 两条查询只认可信 ok 快照；`console._metrics_for_item`
  跳过不可信来源并在 entry 带 `source`/`trusted`；`replay` 时间线只保留可信快照并带 `source` 字段。
- `collect.collect_metrics` 缺省 source 写 `manual:metrics_collect`；`query_metrics` 额外返回
  `source_trusted`/`source_reason`，保留全量审计视图。
