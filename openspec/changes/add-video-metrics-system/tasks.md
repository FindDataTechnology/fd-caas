# Tasks: add-video-metrics-system

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 指标体系（metrics-system）

- [ ] T1.1 `mcp-server/mcp_server/content_loop/metrics.py`：常量 `METRICS_VERSION=1` / `LAYERS`（4 层
  output·quality·effect·loop）/ `METRIC_KEYS` / `DERIVED_KEYS` / `BASE_DAYS=28` / `BAND=0.30` /
  `RATE_ROUND=4` / `PUBLISHED_STATUSES` / `FLOOR_EVIDENCE=1.0` / `FLOOR_SNAPSHOT_OK=0.9` / `METRIC_DEFS`
  （24 条有序指标定义：output 9 + quality 3 + effect 10 + loop 2，每条 11 字段）；`metric_dictionary()`
  （四层 24 条 + counts，纯函数深拷贝）；`derive_effect_metrics(metrics)`（五键 → 五基础 + 五派生率，
  views=0 五率 None，坏输入 `ValueError("invalid_metrics")`）；`evaluate_metric(metric_key, value, *,
  baseline_median=None, baseline_days=0)`（record_only / floor / baseline_band 三策略，state ∈ healthy /
  alert / above_baseline / below_baseline / no_baseline / no_policy / no_value，未知指标
  `ValueError("unknown_metric")`）；`week_window(anchor=None, now=None)`（CST 自然周周一..周日，非法
  `ValueError("invalid_day")`）；`weekly_review(anchor=None, now=None)`（九槽周合计 + effect 平台中位数与
  28 天回看基线 + quality 三率 + loop 两指标 + evaluations；空库不抛错；只读）。
  新增 `mcp-server/tests/test_content_loop_metrics.py`（字典结构、派生五率与坏输入、基线三态与
  no_baseline、floor / record_only / unknown、week_window 跨年周与非法 anchor、空库全 no_data 与 None、
  造数周九槽合计与两周不串、effect 最新快照与基线 days<28 / =28、quality 三率、loop 两指标、只读与缺表）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_metrics.py`。
- [ ] T1.2 工具层与登记面：
  - `tools/content_loop.py` 追加 `metric_dictionary()` 与 `metrics_weekly_review(anchor=None)`
    （非法 anchor → `{ok:false, error:"invalid_day"}`；成功 → `{ok:true, **...}`；只读）；
  - `main.py` 两个名字进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加
    它们；`tests/test_hosted_surface.py`（stdio 53 → 55）；新增 `tests/test_content_loop_metrics_tool.py`
    （工具层造数、非法 anchor、只读行数快照、注册与计数 55）。
  验证：`test_content_loop_metrics_tool.py` + `test_content_loop_metrics.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [ ] T1.3 故事探针 `mcp-server/scripts/story_probe_metrics_system.py`（终端 implement 卡，承接
  `acceptance.yaml` 5 条故事场景证据）：`<scenario-id | all>` CLI；临时 `VAAS_DB_PATH` → `init_schema` →
  经工具层 `metric_dictionary()` / `metrics_weekly_review()` 与模块层 `derive_effect_metrics()` /
  `evaluate_metric()` 断言（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_metrics_system.py all` → 5 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-metrics-system --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。