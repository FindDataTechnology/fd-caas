# Design: add-video-metrics-scorecard

## 分层与数据流

```
metrics.build_scorecard(anchor=None, now=None)              [content_loop/metrics.py]
  ├─ weekly_review(anchor, now) → week_start/week_end/window、output 九槽、quality、loop、evaluations
  ├─ 读窗口内与回看 28 天快照（_window_snapshots + _latest_per_item_platform）
  │    → 每平台 × 10 个效果指标（5 基础 + 5 派生）中位数
  │    → 回看基线与 baseline_days（CST 口径，封顶 28 天）
  │    → evaluate_metric(key, value, baseline_median, baseline_days)
  ├─ 四层 24 行（key/name/layer/unit/owner/definition/value/display/state；effect 带 platforms）
  ├─ evaluations（平台升序 × EFFECT_KEYS + 5 周评估）
  └─ attention（state=="alert" 的评估项）+ counts（total/by_layer/by_state/alerts）

tools.metrics_scorecard(anchor=None)                        [tools/content_loop.py]
  └─ {"ok": True, **build_scorecard}；ValueError invalid_day → {"ok": False, "error": "invalid_day"}

console GET /api/content/scorecard?anchor=                  [content_loop/console_server.py]
  → build_scorecard(anchor)；非法 anchor 400 {"error":"invalid_day"}；POST 405
首页「指标体系体检」section                                 [templates/console/index.html]
  → loadScorecard() 随 loadAll() 刷新：状态计数、attention 告警、四层指标卡片
```

## 关键决策

1. **不新增第二套阈值**：所有判定都走既有 `evaluate_metric`；产出层是 `record_only`（有值 `no_policy`），
   质量/闭环直接复用 `weekly_review` 的 5 个周评估；效果层用与 `weekly_review` 相同的
   `(item, platform)` 最新快照 + 28 天回看基线带逻辑，只是从「仅互动率」扩展到 10 个效果指标。
2. **效果层总体状态按告警优先聚合**：任一平台 `alert` → 总体 `alert`；否则 `below_baseline` →
   `above_baseline` → `healthy` → `no_baseline`。平台明细保留每平台自己的 `value/display/state/baseline/band/items`，
   人能看到是哪个平台出了问题。
3. **`snapshot_coverage` 沿用周评估口径**：指标字典里它是 `baseline_band`，而 `weekly_review` 判它时
   不带基线，因此有值时状态为 `no_baseline`。本 change 不改既有判定行为，scorecard 如实透出，
   避免页面与周复盘/工具的判定不一致。后续若给快照覆盖率接基线，再统一改。
4. **attention 是评估告警的直出**：收集所有 `state=="alert"` 的评估项（quality/loop 的周评估 + 各平台
   效果层评估），不另做去重或加权；同一平台多个相关指标同时告警（如 likes / engagement_rate / like_rate）
   会各自列出，便于定位是哪几个口径跌出基线带。
5. **纯读、确定性**：不引入时间戳、不写表、缺表由 `weekly_review` / `_window_snapshots` 容错；
   同一数据重复调用结果一致。
6. **工具面只加本地只读工具**：`metrics_scorecard` 进 `HOSTED_EXCLUDED`、`CANONICAL_TOOLS`、
   `tool-surface.json` 的 `content-loop` 与 `rules.internal_tools`；stdio 60 / hosted 23。
7. **控制台只读路由**：`/api/content/scorecard` 加入 `_READ_EXACT`，GET 不要求令牌（与其他读面一致），
   POST 统一 405；模板继续零外链；效果层平台状态直接显示在对应指标行的小字上。

## 测试策略

- `test_content_loop_metrics.py`：空库 24 指标全 `no_value`、四层计数；有样本产出/质量/闭环取值与状态；
  效果层 28 天基线带（above_baseline / alert / healthy）与总体告警聚合；attention 精确集合；
  evaluations 25 条顺序；非法 anchor；只读。
- `test_content_loop_metrics_tool.py`：`metrics_scorecard` 空库/样本/非法日期/只读/注册面。
- `test_content_loop_console_server.py`：`GET /api/content/scorecard` 口径、非法 anchor 400、POST 405、
  只读；首页含「指标体系体检」与 `/api/content/scorecard`。
- `test_content_loop_console.py`：模板守卫（仍零外链）。
- `test_mcp_server.py` / `test_hosted_surface.py` / 既有注册测试：stdio 60 / content-loop 30 / hosted 23。
- 故事探针 `story_probe_metrics_scorecard.py`：3 场景（空库+只读；基线判定+告警；控制台接口与页面）。
