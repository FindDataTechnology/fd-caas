# Design: add-video-metrics-trend

## 分层与数据流

```
metrics.build_trend(weeks=4, anchor=None, now=None)          [content_loop/metrics.py]
  ├─ _trend_validate_weeks(weeks) → invalid_weeks；week_window(anchor) → invalid_day
  ├─ 以 anchor 周为终点按时间升序生成 weeks 个 week_start（CST）
  ├─ 每周：weekly_review(anchor=ws, now=now_dt) + build_scorecard(anchor=ws, now=now_dt)
  │    → output / quality / loop / platforms / by_state / alerts
  └─ counts：weeks / weeks_with_alerts / alerts_total / latest_alerts / previous_alerts / alerts_delta

tools.metrics_trend(weeks=4, anchor=None)                     [tools/content_loop.py]
  └─ {"ok": True, **build_trend}；ValueError → {"ok": False, "error": "invalid_weeks|invalid_day|invalid_now"}

console GET /api/content/trend?weeks=&anchor=                 [content_loop/console_server.py]
  → build_trend；页内手动解析 weeks（非法/越界 400 invalid_weeks）；POST 405
首页「多周指标趋势」section + 周次切换控件                       [templates/console/index.html]
  → loadTrend()（固定 weeks=4）、#week-anchor 变更 / 回到本周 → loadWeekViews()（weekly + scorecard + trend）
```

## 关键决策

1. **不新增第二套口径**：每周趋势直接调用 `weekly_review` 与 `build_scorecard`，不复制阈值/基线计算，
   所以「趋势里的本周」与「当前指标体检」逐字段一致。
2. **`now` 只解析一次**：`build_trend` 把解析后的 `now_dt` 传给每一周，避免跨秒漂移；`weekly_review`
   与 `build_scorecard` 都接收 `now` 参数，保证同一调用内窗口与基线一致、重复调用确定。
3. **周次参数严格校验**：`weeks` 拒绝 bool、字符串与浮点（`isinstance(weeks, int) and not isinstance(weeks, bool)`），
   范围 1..12，非法统一 `ValueError("invalid_weeks")`；HTTP 路由先手动 `int()` 解析，再交给 `build_trend`。
4. **告警变化取最近两周**：`latest_alerts` 为最后一周（anchor 周）告警数，`previous_alerts` 为倒数第二周，
   `alerts_delta = latest - previous`；当 `weeks=1` 时二者为 `None`，避免无意义的「较上周 +N」。
5. **平台列表全周期并集升序**：`platforms` 为各周 `platforms` key 的并集排序，页面据此知道有哪些平台出现过。
6. **控制台周次切换共用 anchor**：`weekAnchor()` 读取 `#week-anchor` 的 `YYYY-MM-DD`；weekly / scorecard /
   trend 三个 loader 都带 `anchor`（trend 固定 `weeks=4`），change 事件统一走 `loadWeekViews()`；
   「回到本周」清空日期并重载；表格最新周在上、当前周高亮；模板保持零外链。
7. **工具面只加本地只读工具**：`metrics_trend` 进 `HOSTED_EXCLUDED`、`CANONICAL_TOOLS`、`tool-surface.json`
   的 `content-loop` 与 `rules.internal_tools`；stdio 61 / hosted 23 / content-loop 31。

## 测试策略

- `test_content_loop_metrics.py`：空库 3 周；默认 4 周与 1 周（delta 为 None）；非法 weeks（含 bool/str/float/越界）
  与非法 anchor；两周基线告警样本（上一周 no_baseline 0 告警，当前周 3 条 alert、delta=3、平台摘要）；只读；确定性。
- `test_content_loop_metrics_tool.py`：工具空库/非法参数/有样本/只读/注册面。
- `test_content_loop_console_server.py`：`/api/content/trend` weeks/anchor 校验、默认 4、非法 400、POST 405、只读；
  首页含「多周指标趋势」与 `/api/content/trend`。
- `test_content_loop_console.py`：模板守卫（周次切换、趋势表头、零外链）。
- `test_mcp_server.py` / `test_hosted_surface.py` / 既有注册测试：stdio 61 / content-loop 31 / hosted 23。
- 故事探针 `story_probe_metrics_trend.py`：3 场景（空库+校验；两周告警变化；控制台接口与页面）。