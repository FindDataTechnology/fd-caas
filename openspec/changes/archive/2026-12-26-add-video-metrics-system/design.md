# Design: add-video-metrics-system（M11 指标体系）

## 约束

- 只读：全部函数 / 工具只读本地 sqlite，不建新表、不改 schema、不写行；调用前后各表行数与 `sqlite_master`
  不变。字典 `metric_dictionary()` 是纯函数（不读库）。
- 不联网、不读 cookie / CDP / 平台登录态：全部来自本地台账（`content_items` / `assets` / `distribution` /
  `comment_messages` / `reply_log` / `metrics_snapshots` / `content_notes`）。
- 不依赖 fleet-packs / facet 仓库路径：口径与阈值常量全部内嵌在 fd-caas。
- 时间一律按 **Asia/Shanghai（UTC+8 固定偏移，无夏令时）**；自然周 = 周一 00:00 至下周一 00:00（左闭右开）。
  台账里既有带时区 ISO 串，也有 SQLite `CURRENT_TIMESTAMP` 的 naive 串（视为 UTC），统一转 epoch 后比较；
  坏时间戳跳过该行不抛错。
- **不 import `cadence.py`**（M10 尚未实现，跨 change 实现顺序耦合会让两个 change 互相卡死）：九槽周合计
  在 `metrics.py` 内按周窗口独立实现，口径逐条照 M10 design §1.5 表（同一张表，日窗 → 周窗）。
- 缺表不抛错：先查 `sqlite_master`，缺表视同该源无数据（`no_data` / `None`）。
- 连接用 `database.get_connection()`（`VAAS_DB_PATH` 生效）；一次调用只开一条连接、`with` 块内用完即关。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/metrics.py`

#### 1.0 常量

```python
METRICS_VERSION = 1
LAYERS = (("output", "产出层"), ("quality", "质量层"), ("effect", "效果层"), ("loop", "闭环层"))
METRIC_KEYS = ("views", "likes", "comments", "collects", "shares")
DERIVED_KEYS = ("engagement_rate", "like_rate", "comment_rate", "collect_rate", "share_rate")
BASE_DAYS = 28          # 基线观察期：满 28 天才判
BAND = 0.30             # 健康带 = 基线中位数 ±30%
RATE_ROUND = 4          # 比率统一 round 4 位
PUBLISHED_STATUSES = ("published", "engaging", "analyzed", "learned")
FLOOR_EVIDENCE = 1.0
FLOOR_SNAPSHOT_OK = 0.9
```

`threshold_policy` 三值：`record_only`（只报数不判）/ `baseline_band`（28 天滚动基线带）/ `floor`（硬下限，
定义里另带 `floor` 数值键）。极性 `polarity ∈ {"higher","lower"}`。

#### 1.1 指标字典 `METRIC_DEFS`（24 条，tuple 顺序即 `metrics` 顺序）

每条必含 11 个字段：`key / name / layer / definition / unit / grain / window / sources / owner /
polarity / threshold_policy`（`floor` 策略另带 `floor`）。

**产出层 output（9 条；key、顺序、label、unit、role 与 M10 `KPI_SLOTS` 完全一致）**：
grain=`"day"`，window=`"自然日（Asia/Shanghai）"`，polarity=`"higher"`，threshold_policy=`"record_only"`。

| # | key | name | unit | owner | sources |
|---|---|---|---|---|---|
| 1 | topics_picked | 立项选题 | 个 | scout | `["content_items.created_at"]` |
| 2 | scripts_done | 脚本包 | 份 | writer | `["content_items.script", "content_items.updated_at"]` |
| 3 | clips_rendered | 成片 | 支 | producer | `["assets(type='video').created_at"]` |
| 4 | issues_caught | 拦截 | 处 | reviewer | `["content_items.review", "content_items.reviewed_at"]` |
| 5 | distributions_done | 分发 | 次 | publisher | `["distribution.published_at"]` |
| 6 | replies_sent | 回复 | 条 | engager | `["comment_messages(direction='out').sent_at"]` |
| 7 | leads_found | 线索 | 条 | engager | `["reply_log(action='record', detail.outcome='escalated').created_at"]` |
| 8 | metrics_collected | 数据快照 | 条 | analyst | `["metrics_snapshots(payload.status='ok').fetched_at"]` |
| 9 | lessons_distilled | 复盘结论 | 条 | analyst | `["content_notes(kind='lesson').created_at"]` |

各条 `definition` 用一句话写明计数口径（与 M10 design §1.5 表同一句），如 `issues_caught`：
「`content_items` 中 review 为 dict、reviewed_at 在窗口内、且 passed is False 或 issues 非空的片数（按片计）」。

**效果层 effect（10 条 = 5 基础 + 5 派生）**：
grain=`"item × platform"`，window=`"窗口内每个 (item, platform) 取最新一条 ok 快照"`，
sources=`["metrics_snapshots.payload.metrics"]`，owner=`"analyst"`，polarity=`"higher"`，
threshold_policy=`"baseline_band"`。

| key | name | unit | definition |
|---|---|---|---|
| views | 播放量 | 次 | `metrics_snapshots.payload.metrics.views` 的取值 |
| likes | 点赞数 | 次 | `payload.metrics.likes` 的取值 |
| comments | 评论数 | 条 | `payload.metrics.comments` 的取值 |
| collects | 收藏数 | 次 | `payload.metrics.collects` 的取值 |
| shares | 转发数 | 次 | `payload.metrics.shares` 的取值 |
| engagement_rate | 互动率 | ratio | `(likes + comments + collects + shares) / views`（views<=0 → None） |
| like_rate | 点赞率 | ratio | `likes / views` |
| comment_rate | 评论率 | ratio | `comments / views` |
| collect_rate | 收藏率 | ratio | `collects / views` |
| share_rate | 转发率 | ratio | `shares / views` |

**质量层 quality（3 条）**：

| key | name | unit | definition | grain | window | sources | owner | polarity | threshold_policy |
|---|---|---|---|---|---|---|---|---|---|
| evidence_coverage | 证据完整率 | ratio | 带非空 `source_evidence` 的 content_items / 全部 content_items | as_of | 全量累计 | `["content_items.source_evidence"]` | scout | higher | floor（`floor=1.0`） |
| review_pass_rate | 审片通过率 | ratio | `review.passed is True` 的 / 有 review dict 的 content_items | as_of | 全量累计 | `["content_items.review"]` | reviewer | higher | record_only |
| snapshot_ok_rate | 快照成功率 | ratio | `payload.status=='ok'` 的快照 / 窗口内全部快照 | week | 自然周 | `["metrics_snapshots.payload", "metrics_snapshots.fetched_at"]` | analyst | higher | floor（`floor=0.9`） |

**闭环层 loop（2 条）**：

| key | name | unit | definition | grain | window | sources | owner | polarity | threshold_policy |
|---|---|---|---|---|---|---|---|---|---|
| snapshot_coverage | 快照覆盖率 | ratio | 已发布（status ∈ `PUBLISHED_STATUSES`）content_items 中带 ≥1 条 ok 快照的占比 | as_of | 全量累计 | `["content_items.status", "metrics_snapshots"]` | analyst | higher | baseline_band |
| lessons_active | 有效复盘结论 | 条 | `content_notes(kind='lesson')` 全部行里 `note.expires_at` 缺失或不晚于 now 的条数；没有任何 lesson 行 → `None` | as_of | 截至调用时 | `["content_notes(kind='lesson').note"]` | analyst | higher | record_only |

#### 1.2 `metric_dictionary() -> dict`

```python
{"version": METRICS_VERSION,
 "layers": [{"key": k, "name": n} for k, n in LAYERS],          # 顺序 output/quality/effect/loop
 "metrics": [deepcopy(d) for d in METRIC_DEFS],                  # 24 条
 "counts": {"total": 24, "by_layer": {"output": 9, "quality": 3, "effect": 10, "loop": 2}}}
```

纯函数不读库；返回深拷贝（调用方改返回值不影响模块常量）。

#### 1.3 `derive_effect_metrics(metrics) -> dict`

- 入参必须是 `Mapping`；`METRIC_KEYS` 五键必须都在；每个值必须是 `int`/`float`、**非 bool**、`math.isfinite`
  且 `>= 0`；任一不满足 → `ValueError("invalid_metrics")`。
- `views == 0` → 五个派生率全 `None`（不除零）；否则每率 `round(分子 / views, RATE_ROUND)`。
- 返回 `{views, likes, comments, collects, shares, engagement_rate, like_rate, comment_rate, collect_rate,
  share_rate}`（忽略入参里五键之外的字段）。

#### 1.4 `evaluate_metric(metric_key, value, *, baseline_median=None, baseline_days=0) -> dict`

- `metric_key` 不在字典按键索引 → `ValueError("unknown_metric")`。
- 返回固定形状：

```python
{"metric": metric_key, "value": value, "state": str, "policy": def["threshold_policy"],
 "polarity": def["polarity"], "band": [low, high] | None,
 "baseline_median": baseline_median, "baseline_days": baseline_days}
```

- state 判定顺序：
  1. `value is None` → `"no_value"`；
  2. policy == `"record_only"` → `"no_policy"`；
  3. policy == `"floor"` → `value >= def["floor"]` → `"healthy"`，否则 `"alert"`；
  4. policy == `"baseline_band"`：
     - `baseline_median is None` 或 `baseline_days < BASE_DAYS(28)` → `"no_baseline"`（只记不判，`band=None`）；
     - 否则 `low = round(baseline_median * (1 - BAND), 4)`、`high = round(baseline_median * (1 + BAND), 4)`，
       `band=[low, high]`；polarity `higher`：`value < low` → `"alert"`、`value > high` → `"above_baseline"`、
       否则 `"healthy"`；polarity `lower` 反向：`value > high` → `"alert"`、`value < low` → `"below_baseline"`、
       否则 `"healthy"`。

自测锚点：`baseline_median=0.10, baseline_days=30` → band `[0.07, 0.13]`；0.10→healthy、0.05→alert、
0.30→above_baseline。

#### 1.5 时间工具

- `_epoch(ts) -> float | None`：`str` 支持带 / 不带时区 ISO、`Z` 结尾、`YYYY-MM-DD HH:MM:SS`；naive 一律按
  UTC；`None` / 空串 / 不可解析 → `None`。
- `_parse_now(now) -> datetime`：`None` → `datetime.now(timezone.utc)`；`datetime` naive 视为 UTC；`str` →
  `fromisoformat`（`Z`→`+00:00`）naive 视为 UTC；非法 → `ValueError("invalid_now")`。
- `week_window(anchor=None, now=None) -> dict`：
  - `now` 转 UTC+8 取日期 → `today`；`anchor is None` → 用 `today`；否则 `anchor` 必须严格匹配
    `YYYY-MM-DD` 且为合法日历日，否则 `ValueError("invalid_day")`；
  - `week_start = anchor_date - timedelta(days=anchor_date.weekday())`（周一），`week_end = week_start + 6 天`（周日）；
  - `window.start` = `week_start 00:00:00+08:00` 的 UTC ISO 串；`window.end` = `week_start+7 天 00:00:00+08:00`
    的 UTC ISO 串（半开 `[start, end)`）；
  - 返回 `{"anchor": anchor 原文或 today 串, "week_start": "YYYY-MM-DD", "week_end": "YYYY-MM-DD",
    "window": {"start": "...+00:00", "end": "...+00:00"}}`。
  - 锚点：`anchor="2026-12-30"` → `week_start="2026-12-28"`、`week_end="2027-01-03"`、`window={"start":
    "2026-12-27T16:00:00+00:00","end":"2027-01-03T16:00:00+00:00"}`；`anchor="2027-01-06"` →
    `week_start="2027-01-04"`、`week_end="2027-01-10"`。

#### 1.6 周复盘 `weekly_review(anchor=None, now=None) -> dict`

返回形状：

```python
{
  "version": METRICS_VERSION,
  "anchor": "2026-12-30", "week_start": "2026-12-28", "week_end": "2027-01-03",
  "window": {"start": "...+00:00", "end": "...+00:00"},
  "output": {"slots": [{"key", "label", "role", "unit", "value", "status", "display"} × 9],
             "counts": {"slots_total": 9, "ok": int, "no_data": int}},
  "effect": {"snapshots": {"ok": int, "error": int},
             "platforms": {<platform>: {"items": int, "engagement_rate_median": float | None,
                                        "baseline": {"median": float | None, "days": int},
                                        "state": str}}},
  "quality": {"evidence_coverage": float | None, "review_pass_rate": float | None,
              "snapshot_ok_rate": float | None},
  "loop": {"snapshot_coverage": float | None, "lessons_active": int | None},
  "evaluations": [{"metric", "scope", "value", "state", "policy", "polarity", "band",
                   "baseline_median", "baseline_days"}, ...],
}
```

**output（九槽周合计）**：对 9 个槽位逐条按 M10 design §1.5 同一张表的规则统计 `[window.start, window.end)`
内命中行数（时间列用 `_epoch` 归一化后比较）。`source_any` = 该槽源表在库里存在且至少有一行（不看窗口）。
`source_any` 为假 → `{"status": "no_data", "value": None, "display": "无数据"}`；为真 →
`{"status": "ok", "value": <int>, "display": str(value)}`（窗口内 0 条就是 `0` / `"0"`）。`label` / `role` /
`unit` 取自 1.1 的九槽表。`counts` = `{"slots_total": 9, "ok": n, "no_data": 9-n}`。

**effect**：

- `snapshots`：窗口内 `fetched_at ∈ [start, end)` 的快照行，`payload.status == "ok"` 记 ok，其余记 error。
- 合法 ok 快照（`_snapshot_metrics(payload) -> dict | None`）：payload 为 dict、`status == "ok"`、`metrics`
  为 dict 且五项全为非 bool 有限数字且 ≥0 → 返回五项；否则 None。
- `platforms`：窗口内**合法 ok 快照**，按 `(content_item_id, platform)` 取 `fetched_at` 最新一条（并列取
  后遍历到的），每条算 `engagement_rate = round((likes+comments+collects+shares)/views, 4)`（`views<=0` →
  不计入率）。平台条目：`items` = 该平台最新快照条数；`engagement_rate_median` = 该平台各条率的
  `statistics.median` round 4 位（无可用率 → `None`）。
- `baseline`：回看窗 `[window.start − 28 天, window.start)` 内**合法 ok 快照**，同法每个
  `(content_item_id, platform)` 取最新一条，`median` = 其 `engagement_rate` 中位数（无 → `None`）；
  `days` = `min(28, (week_start(CST 日) − 回看窗内最早 ok 快照的 CST 日).days)`（回看窗内无 ok 快照 → 0；
  天数 < 0 取 0）。
- `state` = `evaluate_metric("engagement_rate", 本周 median, baseline_median=baseline.median,
  baseline_days=baseline.days)["state"]`。

**quality**（非 None 值 `round(..., 4)`）：

- `evidence_coverage`：`content_items` 全表；`source_evidence` 非空（None / 空串 / `"{}"` / `"[]"` / 空容器 /
  空白串都算空）的行数 / 总行数；总行数 0 → `None`。
- `review_pass_rate`：`review` 为 dict 的 `content_items` 中 `passed is True` 占比；无 review 行 → `None`。
- `snapshot_ok_rate`：`ok / (ok + error)`（用 effect.snapshots 两数）；和 0 → `None`。

**loop**：

- `snapshot_coverage`：`content_items` 中 `status ∈ PUBLISHED_STATUSES` 的行里，`metrics_snapshots` 存在至少
  1 条同 content_item_id 的合法 ok 快照（不限窗口）的占比；无已发布行 → `None`。
- `lessons_active`：`content_notes kind='lesson'` 全部行；`note` 是 JSON dict 且 `expires_at` 可解析 →
  `expires_at > now` 才有效；`expires_at` 缺失或不可解析 → 视为有效；**没有任何 lesson 行 → `None`**，
  否则有效条数（int）。

**evaluations**（顺序固定）：

1. 每个平台按名字升序一条：`evaluate_metric("engagement_rate", 该平台 median, baseline_median=baseline.median,
   baseline_days=baseline.days)`，附 `scope = "platform:<name>"`；
2. 按字典顺序 quality 3 条（`evidence_coverage`、`review_pass_rate`、`snapshot_ok_rate`）+ loop 2 条
   （`snapshot_coverage`、`lessons_active`）：`evaluate_metric(key, 周复盘值)`，附 `scope = "week"`。

每条 = `{**evaluate_metric(...), "scope": scope}`（键集与 §1.4 返回一致 + `scope`）。

### 2. 工具层（`mcp-server/mcp_server/tools/content_loop.py` 追加 2 个）

模块函数与工具函数同名：`from mcp_server.content_loop import metrics as metrics_core`（按该文件既有 import
风格 alias）。

```python
@mcp.tool()
def metric_dictionary() -> dict:
    """四层指标字典（产出 / 质量 / 效果 / 闭环，24 个指标的定义、公式、口径、归属与阈值策略）。只读。"""
    return {"ok": True, **metrics_core.metric_dictionary()}

@mcp.tool()
def metrics_weekly_review(anchor: str | None = None) -> dict:
    """按自然周（Asia/Shanghai 周一至周日）的指标复盘面：九槽周合计 + 平台互动率中位数与基线判定 +
    质量三率与闭环两指标。只读。"""
    try:
        return {"ok": True, **metrics_core.weekly_review(anchor=anchor)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}   # "invalid_day"
```

- 两个名字进 `main.py` 的 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`（仅本地 stdio 面；hosted 仍 23）。
- 工具层不吞非 `ValueError` 异常（DB 打不开等让上层 MCP 报错，不伪造数据）。

### 3. 登记面

- `mcp-server/mcp_server/main.py`：`CANONICAL_TOOLS` 加 `metric_dictionary`、`metrics_weekly_review`；
  `HOSTED_EXCLUDED` 同加两个。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组加这两个工具。
- `mcp-server/tests/test_hosted_surface.py`：STDIO 清单与计数 53 → 55（在 M10 的 53 之后；hosted 仍 23）。

### 4. 测试

`mcp-server/tests/test_content_loop_metrics.py`（模块层，`TemporaryDirectory` 内临时 sqlite，`VAAS_DB_PATH`
生效；按需 `init_schema()` 后用 SQL 直接造数）：

- 字典：`[l["key"] for l in layers] == ["output","quality","effect","loop"]`；`len(metrics) == 24`；
  key 唯一；每条 11 字段齐全；`counts == {"total":24,"by_layer":{"output":9,"quality":3,"effect":10,"loop":2}}`；
  output 层 key 序列 == 九槽固定顺序；effect 层五基础 + 五派生；`engagement_rate.definition` 含
  `(likes + comments + collects + shares) / views`；floor 指标（`evidence_coverage` / `snapshot_ok_rate`）带
  `floor`（1.0 / 0.9）；改返回值不影响 `metric_dictionary()` 的再调结果（深拷贝）。
- `derive_effect_metrics`：1000/100/20/30/10 → 0.16 / 0.1 / 0.02 / 0.03 / 0.01；views=0 → 五率 `None` 且
  五基础值原样；缺 `views` / `likes=True` / `likes="100"` / `likes=-1` / `views=float("nan")` →
  `ValueError("invalid_metrics")`。
- `evaluate_metric`：0.10→healthy（band `[0.07, 0.13]`）、0.05→alert、0.30→above_baseline、
  baseline_days=10→no_baseline（band None）、`value=None`→no_value、evidence_coverage 0.5→alert、
  snapshot_ok_rate 0.9→healthy、topics_picked 3→no_policy、`"nope"`→`ValueError("unknown_metric")`；
  polarity=lower 分支：对内部 `_evaluate_def`（或注入改 polarity 的 def 副本）验证 `value>high`→alert、
  `value<low`→below_baseline。
- `week_window`：`anchor="2026-12-30"` → 12-28 / 01-03，window start `2026-12-27T16:00:00+00:00`、end
  `2027-01-03T16:00:00+00:00`；`anchor="2027-01-06"` → 01-04 / 01-10；`anchor=None` + `now` 注入
  （如 `2026-12-31T20:00:00+00:00` = CST 01-01）→ 该周 12-28..01-03；`"2026-13-01"` / `"20261230"` /
  `"bad-day"` → `ValueError("invalid_day")`；`now="bad"` → `ValueError("invalid_now")`。
- 空库：`weekly_review("2026-12-30")` → 九槽全 `status=="no_data"` / `value is None` / `display=="无数据"`、
  `counts == {"slots_total":9,"ok":0,"no_data":9}`、`effect.platforms == {}`、`effect.snapshots == {"ok":0,
  "error":0}`、quality 三键全 None、loop 两键全 None、`evaluations` 5 条全 `state=="no_value"`；不抛错。
- 造数周（CST 2026-12-28..2027-01-03）：按 §1.6 九条规则在周内各插命中行（topics 2 / scripts 1 / clips 1 /
  issues 1 / distributions 1 / replies 1 / leads 1 / metrics 1 / lessons 2），另插边界行：前一天 CST 23:59
  （2026-12-27 23:59+08:00）与下周一 CST 00:00（2027-01-04 00:00+08:00）各 1 条不命中；断言九槽周合计
  与按周窗口直接 SQL 计数一致；同一批行按 `anchor="2027-01-06"` 读该周 → 旧周行不串入；再给次周插行 →
  第一周结果不变（两周互不串）。
- effect：xiaohongshu 一条合法 ok 快照 1000/100/20/30/10 → `items==1`、`engagement_rate_median==0.16`；
  同 item 再插一条更新的快照（如 views=2000, likes=100 → 0.05）→ 取最新（median==0.05）；插 1 条
  `payload.status=="error"` 快照 → `snapshots.error==1` 且不进平台；插 views=0 的 ok 快照 → 率不计入 median
  但 `items` 计入。基线：回看窗放一条 2026-12-01（CST）ok 快照 → `baseline.days == 27` → `state=="no_baseline"`；
  再往前放 2026-11-30 → `days == 28` 且基线 median 0.10、本周 0.16 → `state=="above_baseline"`。
- quality：造 `content_items`（带 / 不带 `source_evidence`）、review dict（passed true/false）、窗口内
  ok / error 快照 → 三率等于手算值并 round 4 位；loop：已发布 item 有 / 无 ok 快照 → `snapshot_coverage`；
  lesson 的行：未过期 / 过期（expires_at 早于 now）/ 缺 expires_at → `lessons_active` 计数，无 lesson 行 →
  None（过期 lesson 计数为 0 而不是 None）。
- 只读：调用前后 `sqlite_master` 与各表行数快照一致；缺表（只建 `content_items`）→ 不抛错，缺表槽 `no_data`。

`mcp-server/tests/test_content_loop_metrics_tool.py`（工具层）：

- `metric_dictionary()` → `ok is True`、24 条、four layers；
- 空库 `metrics_weekly_review("2026-12-30")` → `ok is True`、九槽 `no_data`、`display=="无数据"`；
- 造数后 `metrics_weekly_review("2026-12-30")` → `ok is True`、九槽真实周合计、xiaohongshu median 0.16；
- `metrics_weekly_review("bad")` → `{"ok": False, "error": "invalid_day"}`；
- 只读（调用前后行数不变）；
- 注册：`metric_dictionary` / `metrics_weekly_review` 在 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`、
  `tool-surface.json` 的 `content-loop` 组；stdio 计数 55（hosted 仍 23）。

### 5. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_metrics_system.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；**import `mcp_server` 之前**设 `VAAS_DB_PATH=<tmp>/vaas.db`；每场景独立
  `TemporaryDirectory`；经工具层 `mcp_server.tools.content_loop`（`metric_dictionary` /
  `metrics_weekly_review`）与模块层纯函数（`derive_effect_metrics` / `evaluate_metric`）走真实路径。通过打印
  `PROBE OK <scenario-id>` 退出 0，失败 `PROBE FAIL <scenario-id>: <原因>` 退出 1，未知参数退出 2。
- `acc-cvl-metricsys-1`：`d = metric_dictionary()` → `d["ok"] is True`；layers 四层顺序；`len(metrics)==24`；
  key 唯一；每条 11 字段齐；9 个槽位 key 全在 output 层；`engagement_rate` 的 definition 含
  `(likes + comments + collects + shares) / views`；`counts["by_layer"] == {"output":9,"quality":3,
  "effect":10,"loop":2}`。
- `acc-cvl-metricsys-2`：`derive_effect_metrics({"views":1000,"likes":100,"comments":20,"collects":30,
  "shares":10})` → 0.16 / 0.1 / 0.02 / 0.03 / 0.01；views=0 → 五率 None；缺键 / 负数各抛
  `ValueError("invalid_metrics")`。
- `acc-cvl-metricsys-3`：`evaluate_metric("engagement_rate", v, baseline_median=0.10, baseline_days=30)`：
  0.10→healthy、0.05→alert、0.30→above_baseline；`baseline_days=10`→no_baseline；
  `evaluate_metric("evidence_coverage", 0.5)`→alert；`evaluate_metric("topics_picked", 3)`→no_policy；
  `evaluate_metric("nope", 1)`→`ValueError("unknown_metric")`。
- `acc-cvl-metricsys-4`：空库 `init_schema()` → `metrics_weekly_review("2026-12-30")`：`ok is True`、九槽
  `no_data`、display 无数据、`effect.platforms == {}`、quality / loop 全 None（不抛错）；再按 §4 造数（9 槽
  周内命中行 + 1 条旧周行 + xiaohongshu 合法 ok 快照 1000/100/20/30/10 + douyin 一条 ok 快照 + 1 条 error
  快照）→ `week_start=="2026-12-28"`、`week_end=="2027-01-03"`；九槽周合计值 == 按周窗口直接 SQL 计数；
  `effect.platforms["xiaohongshu"]["items"] == 1` 且 `engagement_rate_median == 0.16`；quality 三键在、
  loop 两键在；`evaluations` 里 metric==`engagement_rate` 且 scope==`platform:xiaohongshu` 的 `state ==
  "no_baseline"`。
- `acc-cvl-metricsys-5`：同一批数据调 `anchor="2026-12-30"` 与 `anchor="2027-01-06"` → 两周 `week_start`
  分别 2026-12-28 / 2027-01-04、`week_end` 2027-01-03 / 2027-01-10；两窗口 `[start,end)` 不重叠；第一周造数
  行不出现在第二周（第二周九槽为次周造数值或 0 / no_data）、次周造数行不出现在第一周；`metrics_weekly_review
  ("bad-day")` → `{"ok": False, "error": "invalid_day"}`。

### 6. 验收环境

- 判据在 worktree 根目录（runCwd）执行：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/<file>`。
- 全量：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests`（CI 同款口径，从仓库根跑）。
- selfcheck：`mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py`。
- `openspec validate add-video-metrics-system --strict`。
- 不联网；不需要任何平台登录态 / cookie / CDP。

## 取舍

- **为什么不新建指标表 / 快照表**：字典、派生、基线、周复盘全是**读时投影**——口径随迭代改，写死快照会背
  历史包袱；台账行（M1–M7）已是事实源，只读聚合零迁移，与「无数据不报 0」的既有语义一致。
- **为什么基线是「回看 28 天自算」而不是存基线表**：基线随每周滚动前移（滚动中位数），存表要维护刷新 job；
  读时按周现算天然正确且零状态；28 天是观察期门槛（不足只记不判），避免第一周拿几天数据当「基线」误报。
- **为什么派生率 views==0 返回 None 而不是 0**：0 播放不是「互动率 0%」而是「还没有播放」，报 0 会把
  「没数据」误读成「效果差」；与 M2 `engagement_rate(views<=0 → None)` 口径一致。
- **为什么 `lessons_active` 无 lesson 行返回 None 而有行但全过期返回 0**：与九槽同一套「无数据 vs 真是 0」语义。
- **为什么周合计不 import `cadence.py`**：M10 尚未实现，跨 change 实现顺序耦合会让两个 change 互相卡死；
  `metrics.py` 内独立实现 9 条周窗口径（与 M10 §1.5 同一张表，日窗 → 周窗），日后合并可抽公共函数。
- **为什么周复盘的效果判定只给「每平台互动率中位数」**：7 天样本小，均值被单条爆款拉偏，中位数稳健；五个
  派生率全做基线判定会放大噪声与样本不足误报，先把最重要的一条判起来（其余四率在字典里可查）。
- **为什么 threshold_policy 用三条枚举（record_only / baseline_band / floor）**：产出计数天然无「好坏」，
  只报数；效果类用滚动基线（因平台而异）；红线用硬 floor（无证据不立题 = 1.0）。每加一个指标都要问它属于
  哪一种，不允许「拍一个阈值」。
- **为什么 `review_pass_rate` 给 record_only**：审片闸本身是强制的（passed=false 不能推进），通过率更多反映
  选题质量而非流程健康，做硬阈值只会逼着岗位放水；只报趋势。

## 验证

1. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_metrics.py mcp-server/tests/test_content_loop_metrics_tool.py mcp-server/tests/test_hosted_surface.py`
2. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` → 全量绿
3. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`
4. `openspec validate add-video-metrics-system --strict`