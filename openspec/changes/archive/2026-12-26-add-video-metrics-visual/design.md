# Design: add-video-metrics-visual

## 分层与数据流

```
metrics.build_trend(weeks, anchor, now)                      [content_loop/metrics.py]
  ├─ _trend_validate_weeks / week_window（既有）
  ├─ 既有 weeks（每周周复盘 + 指标体检）
  └─ series：
       weeks ← 每周 {week_start, week_end, is_anchor_week, alerts_count}
       platforms ← all_platforms 升序：
         points ← 每周该平台快照的 {engagement_rate_median, baseline_median, baseline_days, state, alerts_count}
         latest / previous / delta / baseline_median / baseline_days / state / alert_weeks / alerts_total / best / worst

tools.metrics_trend / GET /api/content/trend               [tools/content_loop.py, console_server.py]
  └─ 原样透传 build_trend（含 series）

templates/console/index.html #trend                         [前端内联 JS Canvas 2D]
  ├─ drawRateChart   → <canvas id="trend-chart-rate">    每平台一条实线（互动率）+ 同色虚线（基线）
  ├─ drawAlertsChart → <canvas id="trend-chart-alerts">  每周需关注告警数柱状
  └─ renderTrendPlatforms → <table id="trend-platform-table"> 平台维度对比
```

## 关键决策

1. **series 只做投影，不重算业务**：`points` 的 `engagement_rate_median` / `baseline_median` /
   `baseline_days` / `state` 直接取对应周 `weeks[i]["platforms"][platform]` 的同名字段；平台告警数按该周
   `alerts` 中 `scope == "platform:<name>"` 计数，保证表格与折线同源。
2. **平台顺序稳定**：`all_platforms` 复用 `weeks` 平台并集升序，`series.platforms` 按同序输出，
   测试与前端配色 `TREND_COLORS` 都按索引映射，重复调用确定性一致。
3. **单周与缺失显式置空**：`previous` 在只有 1 周时为 `None`，`delta` 在任一端缺失时为 `None`；
   `best`/`worst` 仅在该平台至少一个周互动率非空时计算，否则 `None`；空库 `series.platforms == []`。
4. **告警周按平台口径**：`alert_weeks` 统计该平台 `scope="platform:<name>"` 告警数 >0 的周数，
   `alerts_total` 为这些周该平台告警合计；不混入内容级（item scope）告警。
5. **Canvas 零依赖零外链**：不引入图表库、不拼 SVG 命名空间字符串；`setupCanvas` 处理 devicePixelRatio，
   `drawEmptyChart` 画空态提示，模板保持零 `http://` / `https://`。
6. **只动数据投影与控制台展示面**：工具面（stdio 62 / hosted 23 / content-loop 32）、schema、路由集合
   与写动作均不变；`series` 只增字段，既有字段与告警口径不动。

## 测试策略

- `test_content_loop_metrics.py`：空库 series 形状；双平台两周的 points/latest/previous/delta/baseline/
  state/alert_weeks/alerts_total/best/worst 与 weeks 分解交叉一致；单周 delta/previous 为 None；只读、确定性。
- `test_content_loop_console.py`：模板守卫（平台互动率折线图 / trend-chart-rate / trend-chart-alerts /
  平台维度对比 / trend-platform-table / trend-platform-rows / 绘制函数 / `getContext("2d")` / 零外链）。
- `test_content_loop_console_server.py`：`/api/content/trend` 返回 series 且与模块一致；只读。
- 故事探针 `story_probe_metrics_visual.py`：3 场景（空库 series；双平台两周序列与交叉一致；控制台页面与接口）。
