# Design: add-video-content-attribution

## 约束

- **只做确定性归因 v0**：读 `metrics_snapshots` / `comment_threads`（M1 建的表）→ 确定性规则 →
  upsert `content_notes`（kind=`lesson`）→ 可查回。不调 LLM、不联网、无新依赖（stdlib + 既有 sqlite 层）。
- **归因纪律写死**：样本 < `min_items`（默认 3）不下结论、不写库（`insufficient_sample`）；每条 lesson
  带 `evidence`、`confidence`、`sample_size`，observation 文案必含「相关（小样本，非因果）」；
  `expires_at = now + ttl_days`（默认 30 天）；confidence 封顶 0.5（小样本只报相关）。
- **基线是 M1 分支**：本 change 叠在 `drive/add-video-content-loop`（`127178e`）上；
  `content_items` / `comment_threads` / `metrics_snapshots` / `content_notes` 表与 `content_loop` 包
  的既有函数是读面与落点。
- **工具面边界**：2 个新工具仅本地 stdio 面（进 `HOSTED_EXCLUDED`，hosted 仍 23；stdio 38 → 40）。
- **不在本 change 范围**：真实 fetcher（M4）、profile（kind=profile）、回复闸（M6）、
  剪辑环（M5）、团队编制（M3）、审片闸（us-cvl-review-gate）。

## 方案

### 1. 模块与函数（`mcp-server/mcp_server/content_loop/attribution.py`）

常量：

```python
PUBLISHED_STATUSES = ("published", "engaging", "analyzed", "learned")
METRIC_KEYS = ("views", "likes", "comments", "collects", "shares")
RELATED_PHRASE = "相关（小样本，非因果）"
```

辅助：

- `_payload(raw)`：`json.loads` 失败或非 dict → `{}`。
- `_is_ok_snapshot(payload)`：`payload.get("status") == "ok"` 且 `payload.get("metrics")` 是 dict 且
  `METRIC_KEYS` 五键齐全且五值为数字（int/float，bool 不算数）。
- `engagement_rate(metrics)`：`views = metrics["views"]`；`views <= 0` → `None`；
  否则 `(likes + comments + collects + shares) / views`（float）。

#### 1.1 `select_eligible_items(conn, min_days=2) -> list[dict]`

- `SELECT * FROM content_items WHERE status IN ('published','engaging','analyzed','learned')`。
- 对每条：`SELECT platform, fetched_at, payload FROM metrics_snapshots WHERE content_item_id=? ORDER BY fetched_at ASC, id ASC`；
  过滤 `_is_ok_snapshot` 的行；`days = sorted({fetched_at[:10] for 该行})`；
  `len(days) >= min_days` 才算 eligible。
- 返回 `[{"id", "slug", "title", "status", "days": [...], "n_ok": int}, ...]`（**按 id 升序**，确定性）。

#### 1.2 `derive_lessons(conn, min_items=3, min_days=2, ttl_days=30, now=None) -> dict`

`now` 缺省 `datetime.now(timezone.utc)`；`now_iso = now.isoformat(timespec="seconds")`；
`expires_at = (now + timedelta(days=ttl_days)).isoformat(timespec="seconds")`。

**样本门**：

```python
eligible = select_eligible_items(conn, min_days)
n = len(eligible)
if n < min_items:
    return {"ok": False, "error": "insufficient_sample", "have": n, "need": min_items,
            "message": f"insufficient_sample：eligible content_item {n} 条 < 需要 {min_items} 条（每条 ≥{min_days} 天 ok 快照）；不产出 lesson"}
```

样本门不过时 **MUST NOT 写任何 `content_notes` 行**（也不更新已有行）。

过闸后：

```python
sample_size = {"items": n, "days": min(len(it["days"]) for it in eligible)}
confidence = round(min(0.5, 0.1 * n), 2)          # n=3 → 0.3；封顶 0.5
```

对每个 eligible item：取每个平台**最新**一条 ok 快照（`fetched_at` 最大，平手取 `id` 最大），
得到 `per_platform = {platform: engagement_rate(metrics)}`（rate 为 None 的平台不进 dict）；
`item_rate = mean(非 None 的 rates)`（全 None → 该 item 不参与规则 B 的排名）。

三条确定性规则（按序执行，产出 lesson 列表）：

| 规则 | 触发条件 | lesson id | note.kind |
|---|---|---|---|
| A 平台对比 | ≥2 个平台各有 ≥1 个有效 rate，且 `max(平台 mean) >= min(平台 mean) * 1.2` | `lesson-platform-<top_platform>` | `format` |
| B 头部内容 | 至少 1 条 item 有 rate | `lesson-top-item-<item_id>` | `topic` |
| C 评论量 | eligible items 的 `comment_threads` 总数 > 0，且最高那条 `c >= max(2, 2 * (total / n))` | `lesson-comment-top-<item_id>` | `topic` |

各规则的 `note`（JSON 对象，`json.dumps(..., ensure_ascii=False)` 落库）：

- **A**：
  ```json
  {"kind": "format",
   "observation": "平台 <top> 的平均互动率 16.0%（3 条）高于 <low> 的 7.0%；相关（小样本，非因果）",
   "evidence": {"platform": "<top>", "mean_rate": 0.16, "baseline": {"platform": "<low>", "mean_rate": 0.07},
                "content_item_ids": ["..."]},
   "sample_size": {"items": 3, "days": 2}, "confidence": 0.3, "related_not_causal": true}
  ```
  （`mean_rate` / `mean` 保留 4 位小数；observation 里比率写成 `{x:.1%}`。）
- **B**：
  ```json
  {"kind": "topic",
   "observation": "样本内互动率最高：「<title>」16.0%（样本中位 7.5%）；相关（小样本，非因果）",
   "evidence": {"content_item_id": "<id>", "engagement_rate": 0.16, "median_rate": 0.075,
                "per_platform": {"xiaohongshu": 0.16}},
   "sample_size": {"items": 3, "days": 2}, "confidence": 0.3, "related_not_causal": true}
  ```
  `median_rate` = 参与排名的 item rate 的中位数（`statistics.median`）。
- **C**：
  ```json
  {"kind": "topic",
   "observation": "「<title>」的评论数最多（6 条，样本均值 2.0）；相关（小样本，非因果）",
   "evidence": {"content_item_id": "<id>", "comments": 6, "mean_comments": 2.0, "total_comments": 6},
   "sample_size": {"items": 3, "days": 2}, "confidence": 0.3, "related_not_causal": true}
  ```

落库（每条 lesson 一行，**id 确定 → upsert**）：

```sql
INSERT INTO content_notes (id, kind, content_item_id, note, confidence, expires_at, created_at)
VALUES (?, 'lesson', ?, ?, ?, ?, ?)
ON CONFLICT(id) DO UPDATE SET
  kind=excluded.kind, content_item_id=excluded.content_item_id,
  note=excluded.note, confidence=excluded.confidence, expires_at=excluded.expires_at
```

（`content_item_id`：A 为 NULL；B / C 为该 item id。`created_at = now_iso`。）

返回值：

```python
{"ok": True, "written": len(lessons),
 "lessons": [{"id", "kind", "content_item_id", "observation", "confidence", "expires_at"}, ...],
 "sample_size": sample_size, "eligible_items": [id, ...]}
```

#### 1.3 `list_lessons(conn, content_item_id=None, valid_only=True, limit=50, now=None) -> dict`

- `SELECT * FROM content_notes WHERE kind='lesson'`（给了 `content_item_id` 则 `AND content_item_id=?`），
  `ORDER BY created_at DESC, id ASC`。
- 每行：`note = _payload(row["note"])`；`expired = bool(row["expires_at"]) and row["expires_at"] <= now_iso`。
- `valid_only=True` → 过滤掉 `expired` 的行；`limit` 截断。
- 返回 `{"items": [{"id", "kind": "lesson", "content_item_id", "note", "confidence", "expires_at",
  "created_at", "expired"}...], "count": len(items)}`。

### 2. 工具（`mcp-server/mcp_server/tools/content_loop.py` 追加 2 个）

- `lessons_derive(min_items: int = 3, min_days: int = 2, ttl_days: int = 30) -> dict`
- `lessons_list(content_item_id: str | None = None, valid_only: bool = True, limit: int = 50) -> dict`

薄封装：`get_connection()` → 调 `attribution.derive_lessons` / `list_lessons` → 原样返回 dict。
显式签名（FastMCP 要能生成 JSON schema）。

### 3. 登记面

- `main.py`：`from .tools.content_loop import (..., lessons_derive, lessons_list)`；
  2 个加进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组的 `tools` 追加 `lessons_derive`、`lessons_list`。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 2 个 → 计数 38 → 40；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改（hosted 面没变）。

### 4. 测试

- `mcp-server/tests/test_content_loop_attribution.py`（1.1）：
  样本门（1 条 → `insufficient_sample`、0 行）；3 条 × 2 天 → 产出 lesson、observation 含
  「相关（小样本，非因果）」、note 带 evidence / sample_size / confidence；confidence == 0.3；
  `expires_at` = now + 30d；重跑幂等（行数不变）；同 id 更新；过期行 `valid_only=True` 过滤掉；
  平台差 ≥20% 触发规则 A；评论量规则 C 触发。
- `mcp-server/tests/test_content_loop_attribution_tools.py`（1.2）：
  工具函数走 temp DB（monkeypatch `database.DB_PATH`）端到端 → `ok=True`；
  `CANONICAL_TOOLS` 含两工具、`HOSTED_EXCLUDED` 含两工具。

### 5. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_content_attribution.py`）

蓝图 story `us-cvl-lessons-feedback` 的 2 个场景（`acc-cvl-lessons-1` / `acc-cvl-lessons-2`）由
`acceptance.yaml` 逐条声明，挂在**终端 implement 卡**（本 change 是 1.3）的 gate 上。

- **CLI**：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_attribution.py <scenario-id | all>`。
  单场景通过打印 `PROBE OK <id>` 退出 0；失败打印断言与真实值退出 1；`all` 跑 2 条；未知参数退出 2。
- **隔离**：每个场景一个 `tempfile.TemporaryDirectory()` 里的新 sqlite 文件：import `mcp_server`
  **之前** `os.environ["VAAS_DB_PATH"] = <tmp>/vaas.db`，再 `init_schema()`；经
  `mcp_server.tools.content_loop` 的工具（`content_item_create/update`、`metrics_collect`、
  `lessons_derive`、`lessons_list`）走真实路径。不联网。
- **acc-cvl-lessons-1**（3 条已发布 item × 2 天快照 + 评论 → 写出 lesson）：
  1. 建 3 条 content_item（`content_item_create(title="probe-a"/"probe-b"/"probe-c")`），
     每条用 `content_item_update(status=...)` 沿链
     `scripted→produced→reviewed→confirmed→publishing→published` 推到 `published`。
  2. 每条用 `metrics_collect(item_id, "xiaohongshu", raw=<canonical metrics dict>, fetched_at=...)`
     写两天快照：`2026-12-23T01:00:00+00:00` 与 `2026-12-24T01:00:00+00:00`：
     - A: views=1000, likes=100, comments=20, collects=30, shares=10 → rate 0.16
     - B: views=1000, likes=50, comments=10, collects=10, shares=5 → rate 0.075
     - C: views=1000, likes=30, comments=5, collects=5, shares=5 → rate 0.045
  3. 往 `comment_threads` 插若干评论（可直接 SQL `INSERT`，至少给 A 插 3 条、B 插 1 条）。
  4. `r = lessons_derive()` → 断言 `r["ok"] is True`、`r["written"] >= 1`。
  5. `SELECT * FROM content_notes WHERE kind='lesson'`：
     - 行数 ≥ 1；
     - 每行 `json.loads(note)`：`observation` 含 `相关（小样本，非因果）`；`evidence` 非空 dict；
       `sample_size["items"] == 3`；`0 < confidence <= 0.5`；`expires_at` 非空且 > 当前 UTC；
     - `abs(row["confidence"] - note["confidence"]) < 1e-9`；
     - 存在 id 为 `lesson-top-item-<A 的 id>` 的行（A 的 rate 最高）。
  6. `lessons_list()["count"] >= 1` 且 items 与上面 id 集合相交。
- **acc-cvl-lessons-2**（只有 1 条内容有快照 → 不产出 lesson）：
  1. 新 temp DB：`init_schema()`；建 1 条 content_item 并推到 `published`；
     `metrics_collect` 写 2 天 xiaohongshu ok 快照（同上数值）。
  2. `r = lessons_derive()` → 断言 `r["ok"] is False`、`r["error"] == "insufficient_sample"`、
     `r["have"] == 1`、`r["need"] == 3`、`r["message"]` 非空。
  3. `SELECT COUNT(*) FROM content_notes` == 0；`lessons_list()["count"] == 0`。
- **注意**：探针里 `metrics_collect` 的 `raw` 传 canonical metrics dict（`{"views":..,"likes":..,
  "comments":..,"collects":..,"shares":..}`）——M1 设计里适配器对 canonical 输入 MUST 接受。

### 6. 验收环境

- 判据在 worktree 根目录（runCwd）执行：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/<file>`。
  （worktree 内已建好 `mcp-server/.venv`：`uv venv --python 3.13` + `uv pip install -e ".[dev]"`；
  `.venv/` 在 `.gitignore`。）
- 全量基线（M1 分支实测）：`713 passed, 25 skipped`，约 33s。
- selfcheck：`mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`。

## 取舍

- **为什么规则只有 3 条、阈值写死**：v0 要的是「可复现、可审、可单测」；规则复杂了没有样本支撑。
  规则 A 用 1.2× 相对差，B 永远给一条头部观察，C 需要 ≥2× 均值且 ≥2 条评论。
- **为什么 confidence 封顶 0.5**：小样本只报相关；0.1×n 随样本线性上升，3 条 → 0.3，5 条 → 0.5。
- **为什么 lesson id 是确定性的**（`lesson-platform-<p>` / `lesson-top-item-<id>` / `lesson-comment-top-<id>`）：
  同一批数据重跑应当更新而不是重复累积；配合 `ON CONFLICT(id) DO UPDATE` 幂等。
- **为什么 `content_item_id` 对平台规则是 NULL**：平台对比是跨内容的观察，不隶属于单条。
- **拒绝的做法**：让归因调 LLM 写「洞察」（不可复现、不可测）；把 lessons 写进 `content_notes` 之外
  的 JSON 文件（第二套账本）；没样本时硬凑 lesson。

## 验证

1. `openspec validate add-video-content-attribution --strict` → 0。
2. 各实现卡 pytest 逐条通过（`test_content_loop_attribution.py` / `test_content_loop_attribution_tools.py`）。
3. 全量 `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` 通过
   （`tests/test_hosted_surface.py` 已同步：stdio 40 / hosted 23）。
4. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`。
5. 故事探针：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_attribution.py all`
   → 2 个 `PROBE OK`，退出 0。
6. 负例自证：只有 1 条 eligible 时 `insufficient_sample` 且 `content_notes` 0 行；重跑 `lessons_derive`
   行数不变（同 id upsert）。