# Design: add-video-weekly-report

## 分层与数据流

```
weekly_report.build_weekly_report(anchor=None, weeks=4, now=None)      [content_loop/weekly_report.py]
  ├─ default_report_anchor(now)  → 上一完整自然周周日（周一跑上周日结束的周）
  ├─ metrics.build_trend(weeks, anchor, now)  +  metrics.build_scorecard(anchor, now)
  ├─ _platform_rows(trend.series.platforms) → 平台对比摘要（latest/previous/delta/baseline/state/告警周...）
  ├─ _verdict(counts) → clean / converging / expanding / stable
  ├─ _build_insights(latest, platforms, counts, quality, loop) → highlights / risks / actions（去重）
  └─ _render_markdown(report) → 中文 Markdown（本周结论 / 亮点 / 需关注告警 / 平台维度对比 / 建议动作）

weekly_report.generate_weekly_report(...)                                → INSERT weekly_reports（同周幂等）
  ├─ 非 force 且同 week_start 有 ok=1 → {ok:true, not_due:true, reason:"already_generated", report}
  └─ 否则 build_weekly_report → summary JSON（去 markdown）+ markdown 落库 → {ok:true, not_due:false, report}
weekly_report.list_weekly_reports(limit=10)                              → {ok,version,total,count,latest,reports}

tools.metrics_weekly_report(anchor=None, weeks=4)                        [tools/content_loop.py, main.py]
  └─ 只读 build_weekly_report；ValueError → {ok:false, error:"invalid_day|invalid_weeks|invalid_now"}

CLI: python -m mcp_server.content_loop.weekly_report | scripts/content_weekly_report.py
  └─ database.init_schema() → generate_weekly_report(trigger="cli") → stdout JSON，ok=0 / 失败=1

控制台 console_server.py + templates/console/index.html
  ├─ GET /api/content/reports?limit=       → list_weekly_reports（非法 limit 400 invalid_limit）
  └─ POST /api/content/reports/generate    → 令牌门 + 参数校验 → generate_weekly_report(trigger="console")
首页「周报」区块：生成按钮、最新周报 Markdown（pre-wrap）、历史列表；loadAll() 同步刷新
```

## 关键决策

1. **周报不另立指标口径**：周报内容直接取 `build_trend`（含 `series` 平台对比与告警）与 `build_scorecard`
   的结果，周结论/亮点/风险/动作只做规则化摘要与去重，不重新计算阈值或基线；趋势与体检任一变化自动反映到周报。
2. **默认「上一完整自然周」**：`default_report_anchor` 取 `today - (weekday+1)` 天（周一=1 … 周日=7），
   即周一跑出刚结束的上一周、周日跑出上周日结束的那周；周内任意一天作为 `anchor` 落在同一自然周，落库按
   `week_start` 幂等，所以舰队日节奏可以每天调用 `content_weekly_report.py`，每个自然周只生成一期。
3. **幂等以 `week_start` 为键、`ok=1` 为准**：同一自然周已有成功周报时默认不新增行，直接返回原 report
   （保留原 id/trigger/created_at）；`force=True` 才追加新一期；不删旧行，历史按 `id DESC` 新→旧展示。
4. **summary 与 markdown 双存**：`summary` 存报告结构（去 markdown）便于读面校验与后续筛选，`markdown`
   存渲染文本便于控制台直接展示与归档；`_row_to_item` 读时解析 summary，损坏时回退 `{}`。
5. **只读合成与写入分离**：`build_weekly_report` 与 `metrics_weekly_report` 工具纯只读、确定性；
   只有 `generate_weekly_report`（CLI / 控制台按钮）写 `weekly_reports`，其他表不动。
6. **参数校验沿用既有错误码**：`weeks` 走 `metrics._trend_validate_weeks`（1..12 非 bool 整数）；
   `anchor` 非 `YYYY-MM-DD` → `invalid_day`；`limit` 非 1..100 非 bool 整数 → `invalid_limit`；
   控制台 `weeks` 非整数或 `force` 非布尔 → 400 `invalid_body`；工具层捕获 ValueError 返回 `{ok:false,error}`。
7. **工具面与自检**：`metrics_weekly_report` 进 `HOSTED_EXCLUDED`、`CANONICAL_TOOLS`、`tool-surface.json`
   的 `content-loop` 与 `rules.internal_tools`；stdio 62（23 hosted + 6 publish + 1 维护 + 32 content-loop）。
8. **控制台模板零外链**：周报 Markdown 用 `textContent` 写入 `<pre>`，不拼 HTML、不引外部库；生成按钮
   调用写路由后统一 `loadAll()` 刷新周报与其它读面。

## 测试策略

- `test_content_loop_weekly_report.py`：默认 anchor 边界（周一/周三/周日）；空库 build 结构/Markdown/只读；
  样本两周告警（verdict expanding、平台对比、告警明细、动作/风险、Markdown 行）；generate 幂等 / force /
  触发源 / 列表新→旧 / 缺表 / 非法参数；跨自然周多次生成；CLI `main`（rc/JSON/错误码）与脚本子进程；
  `metrics_weekly_report` 工具只读、参数校验与注册面。
- `test_content_loop_console_server.py`：GET `/api/content/reports` 初始空 / limit 非法 400 / 只读；
  POST `/api/content/reports/generate` 无令牌 403、非法 anchor/weeks/body/非 JSON 400、成功后 GET 可见、
  同周幂等不增行、force 增行；POST 读路由与 GET 写路由 405；首页含周报区块。
- `test_content_loop_console.py`：模板守卫（周报 / 生成周报 / report-generate / report-latest /
  report-history / 两条路由 / renderReports / loadReports / 零外链）。
- 工具面计数测试：`test_hosted_surface.py`（stdio 62 / content-loop 32 / hosted 23）、`test_mcp_server.py`、
  `test_content_loop_sync.py`、`test_content_loop_cadence_tool.py`、`test_content_loop_metrics_tool.py`。
- 故事探针 `story_probe_weekly_report.py`：3 场景（CLI 幂等与落库；内容/Markdown/工具只读；控制台读面与生成）。
