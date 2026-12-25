# Design: add-video-loop-replay

## 约束

- **只读**：`content_item_timeline` 不写任何表（含 `reply_log`）；纯投影：从 `content_items` 的 `review` /
  `created_at`、`distribution`（经 assets.slug）、`comment_threads`、`comment_messages`（out 方向）、
  `metrics_snapshots`、`content_notes` 读出事件并排序。
- **不新增表、不加列**：不改 M1–M8 任何表结构或工具行为；只**追加** 1 个模块 + 1 个工具。
- **复用 M1 读面**：`item` 字段直接取 `store.get_item(item_id_or_slug)`（含 JSON 解码与 `distributions`），
  不再另写一份 item 查询；id 与 slug 的定位规则随 `store.get_item` 一致。
- **无新依赖**：stdlib + 既有 sqlite 封装（`mcp_server.db.database.get_connection`，`row_factory=sqlite3.Row`）。
- **可复现**：不联网；时间只做排序键，不做「距今多久」之类依赖当前时刻的派生。
- **不在本 change 范围**：`comment_messages` 的 `direction='in'` 消息（M1/M6 未写入该方向）；`reply_log` 审计行
  入时间线（避免与 comment/reply 事件重复）；跨 content_item 的聚合看板（facet 视图后续）；fleet cadence。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/replay.py`

常量：

```python
REPLAY_VERSION = 1
EVENT_TYPES = ("created", "review", "distribution", "comment", "reply", "metrics", "note")
DEFAULT_LIMIT = 100
MIN_LIMIT = 1
MAX_LIMIT = 500
```

#### limit 校验

```python
def normalize_limit(limit) -> int
```
- `isinstance(limit, bool)` 或 `not isinstance(limit, int)` 或 `limit < MIN_LIMIT` 或 `limit > MAX_LIMIT`
  → `raise ValueError("invalid_limit")`；否则返回 `limit`。

#### 时间键

```python
def _epoch(at) -> float | None
```
- `at` 为 None / 空串 → None；`str(at).strip().replace("Z", "+00:00")` 后 `datetime.fromisoformat`：
  成功 → 按 UTC 取 `.timestamp()`（naive 视为 UTC）；解析失败 → None。
- 排序键 `(epoch is None, epoch if epoch is not None else 0.0, str(at or ""), seq)`：**跨格式可比**
  （SQLite `CURRENT_TIMESTAMP` 的 `YYYY-MM-DD HH:MM:SS` 与 ISO 带时区串按真实时刻排，不按字面）；
  `at=None` 的排最后；同一时刻按 `seq`（追加顺序：created → review → distribution → comment → reply →
  metrics → note，各自内部按 SQL 的 ORDER BY）稳定。

#### 事件（都走 `database.get_connection()`；一次 `build_timeline` 开一条连接，用完即关）

| type | 来源 | at | 字段 |
|---|---|---|---|
| created | item 行 | `created_at` | `slug`, `title` |
| review | `item["review"]`（dict 且非空才产事件） | `reviewed_at` 或 `updated_at` | `passed`, `issues`, `checks`, `reviewer`, `note` |
| distribution | `SELECT d.platform, d.url, d.status, d.recipient, d.published_at, d.created_at FROM distribution d JOIN assets a ON a.id = d.asset_id WHERE a.slug = ? ORDER BY d.id` | `published_at` 或 `created_at` | `platform`, `url`, `status`, `recipient` |
| comment | `SELECT id, platform, author, text, category, sentiment, status, first_seen_at FROM comment_threads WHERE content_item_id = ? ORDER BY first_seen_at, id` | `first_seen_at` | `thread_id`(=id), `platform`, `author`, `text`, `category`, `sentiment`, `status` |
| reply | `SELECT m.id AS message_id, m.thread_id, t.platform, m.text, m.drafted_by, m.approved_by, m.sent_at FROM comment_messages m JOIN comment_threads t ON t.id = m.thread_id WHERE t.content_item_id = ? AND m.direction = 'out' ORDER BY m.id` | `sent_at`（未发为 None） | `message_id`, `thread_id`, `platform`, `text`, `drafted_by`, `approved_by`, `sent`(= `sent_at` 非空) |
| metrics | `SELECT id AS snapshot_id, platform, fetched_at, payload FROM metrics_snapshots WHERE content_item_id = ? ORDER BY fetched_at, id` | `fetched_at` | `snapshot_id`, `platform`, `status`(=payload.status), `metrics`(=payload.metrics) |
| note | `SELECT id AS note_id, kind, note, confidence, expires_at, created_at FROM content_notes WHERE content_item_id = ? ORDER BY created_at, id` | `created_at` | `note_id`, `kind`, `note`(json 解码, 坏 JSON → 原串), `confidence`, `expires_at` |

- `slug` 为 None 的 item → distribution 跳过（不查 `a.slug = NULL`）。
- `payload` 为 NULL / 非 JSON → `{}`（`status` / `metrics` 为 None，不抛错）；`content_notes.note` 坏 JSON → 原串。
- 每类事件追加时带自增 `seq`（模块内局部计数器，从 0 起，按上表顺序遍历）。

```python
def build_timeline(item_id_or_slug, limit=DEFAULT_LIMIT) -> dict
```
1. `limit = normalize_limit(limit)`；
2. `item = store.get_item(item_id_or_slug)`；`item is None` → `raise LookupError("not_found")`；
3. 读七类事件 → 排序 → `total = len(events)`；`counts = {"events": total, "comments": n_comment,
   "replies": n_reply, "distributions": n_dist, "metrics": n_metrics, "notes": n_note}`；
4. `truncated = total > limit`；`events = events[:limit]`；
5. 返回 `{"item": item, "counts": counts, "events": events, "limit": limit, "truncated": truncated}`。

### 2. 工具层（`mcp-server/mcp_server/tools/content_loop.py` 追加 1 个）

```python
def content_item_timeline(item_id_or_slug, limit=100) -> dict
```
- `build_timeline(item_id_or_slug, limit)`；`LookupError` → `{"ok": False, "error": "not_found",
  "item_id_or_slug": item_id_or_slug}`；`ValueError("invalid_limit")` → `{"ok": False, "error":
  "invalid_limit", "allowed": "1..500"}`；成功 → `{"ok": True, **data}`；
- 不抛异常（入参错也是结构化失败返回）。

### 3. 登记面

- `main.py`：`from .tools.content_loop import (...)` 追加 `content_item_timeline`；名字进 `CANONICAL_TOOLS` 与
  `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组 `tools` 追加 `content_item_timeline`。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 `content_item_timeline` → 50 → 51；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改（hosted 面没变；internal 组不出现即通过）。

### 4. 测试

`mcp-server/tests/test_content_loop_replay.py`（模块层，tmp sqlite，`VAAS_DB_PATH` + `init_schema`；夹具 SQL 直插）：

- `normalize_limit`：100 → 100；0 / 501 / -1 / `"9"` / `True` / `None` → `ValueError("invalid_limit")`。
- 空链：`content_items` 一条 `status='idea'`（`created_at='2026-12-25 01:00:00'`，SQLite 格式）→
  `events == [{"type":"created", ...}]`；`counts == {"events":1,"comments":0,"replies":0,"distributions":0,
  "metrics":0,"notes":0}`；`truncated is False`；`limit == 100`。
- 全链夹具：item（`created_at='2026-12-25 01:00:00'` SQLite 格式、`updated_at` 同、`review` JSON 含
  `passed:true` / `reviewed_at:"2026-12-25T02:00:00+00:00"` / `reviewer:"rv"` / `checks` 四查全 true）、
  `assets`+`distribution`（xiaohongshu, url, status uploaded, published_at `2026-12-25T03:00:00+00:00`）、
  `comment_threads` 2 条（`first_seen_at` 分别为 `2026-12-25T04:00:00+00:00` 与 `2026-12-25 04:10:00`）、
  `comment_messages` out 2 条（1 条 `sent_at="2026-12-25T05:00:00+00:00"`、1 条 `sent_at NULL`）、
  `metrics_snapshots` 1 条（payload `{"status":"ok","metrics":{...}}`，fetched_at `2026-12-25T06:00:00+00:00`）、
  `content_notes` 1 条（kind lesson，note JSON，created_at `2026-12-25T07:00:00+00:00`）：
  - `[e["type"] for e in events] == ["created","review","distribution","comment","comment","reply",
    "metrics","note","reply"]`（`at=None` 的草稿 reply 排最后）；`events[-1]["sent"] is False`；
  - `counts == {"events":9,"comments":2,"replies":2,"distributions":1,"metrics":1,"notes":1}`；`truncated is False`；
  - 字段：review `passed is True` / `reviewer=="rv"`；distribution `platform=="xiaohongshu"` 且 `url` 非空；
    metrics `status=="ok"` 且 `metrics["views"]==100`；note `kind=="lesson"` 且 `note["observation"]` 非空；
    已发 reply `sent is True` 且 `message_id` 是 int。
  - 混合格式排序：`created`（SQLite 格式）仍排在 `review`（ISO 格式）之前（`_epoch` 归一化）。
- 截断：`build_timeline(id, limit=2)` → `len(events)==2`、`truncated is True`、`counts["events"]==9`。
- 未知：`build_timeline("nope")` → `LookupError`；slug 定位：`build_timeline("s-1")["item"]["id"] == "ci-1"`。
- 脏数据：`metrics_snapshots.payload = "not-json"` 的那条事件 `status is None`、不抛错。

`mcp-server/tests/test_content_loop_replay_tool.py`（工具层，tmp sqlite，走 M1/M6/M7 真工具造夹具）：

- `content_item_create`→`content_item_update` `scripted`→`produced`→`review_submit(passed=True, checks=四查全 True)`
  →`content_item_update` `confirmed`→`publishing`→`published`；`insert_asset(type="video", slug=slug,
  stage="rendered")` + `publish_record(slug, "xiaohongshu", url=...)`；`engagement_collect` 2 条 canonical 评论 →
  `engagement_classify` + `engagement_draft`（1 条草稿）；`metrics_collect(item, "xiaohongshu", raw={"views":100,
  "likes":5,"comments":2,"collects":1,"shares":0})`；SQL 插 1 行 `content_notes`（kind lesson）：
  - `content_item_timeline(item_id)` → `ok is True`、`item["id"]==item_id`、事件类型含七类、
    `counts["comments"]==2`、`counts["replies"]==1`、`counts["distributions"]==1`、`counts["metrics"]==1`、
    `counts["notes"]==1`；`content_item_timeline(slug)["item"]["id"] == item_id`。
- 未知 id → `ok is False, error=="not_found"`；空串同。
- 非法 limit（0 / 501 / `"9"` / True）→ `ok is False, error=="invalid_limit", allowed=="1..500"`。
- 只读：对所有表 `SELECT COUNT(*)` 前后快照 → 调 `content_item_timeline` → 逐表相等。
- 注册：`content_item_timeline` 出现在 `tools/content_loop.py` / `main.py` / `tool-surface.json`；
  `test_hosted_surface.py` 计数 51。

### 5. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_loop_replay.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；**import `mcp_server` 之前**设 `VAAS_DB_PATH=<tmp>/vaas.db`；每场景独立
  `TemporaryDirectory`；经 `mcp_server.tools.content_loop` 与 `mcp_server.tools.publish` 走真实路径。
  通过打印 `PROBE OK <scenario-id>` 退出 0，失败 `PROBE FAIL <scenario-id>: <原因>` 退出 1，未知参数退出 2。
- `acc-cvl-replay-1`：
  a) `content_item_create(title="探针回放", slug="probe-loop-replay")` → `content_item_update` 依次 `scripted`、
     `produced` → `review_submit(id, passed=True, checks=四查全 True, reviewer="probe")` → `content_item_update`
     `confirmed` → `publishing` → `published`；
  b) SQL 插 asset：`INSERT INTO assets(id, slug, type, stage) VALUES ('asset-probe-replay','probe-loop-replay',
     'video','rendered')` → `publish_record("probe-loop-replay", "xiaohongshu",
     url="https://www.xiaohongshu.com/explore/probe-replay")` 不抛；
  c) `engagement_collect(id, "xiaohongshu", raw={"comments":[c1, c2]})`（canonical：`platform_comment_id` /
     `author` / `text` / `created_at`）→ `engagement_list(content_item_id=id)` 取 t1、t2：
     - t1：`engagement_classify(t1, "consult")` → `engagement_draft(t1, "感谢咨询，详情看主页～")`（保留未发草稿）；
     - t2：`engagement_classify(t2, "other")` → `engagement_draft(t2, "谢谢支持")` → `reply.set_transport(fake)` →
       `engagement_reply(t2, approved_by="probe", url="https://www.xiaohongshu.com/explore/probe-replay")` → 成功后
       `set_transport(None)` 复位；
  d) `metrics_collect(id, "xiaohongshu", raw={"views": 100, "likes": 5, "comments": 2, "collects": 1, "shares": 0})`；
  e) SQL 插 `content_notes`：`('note-probe-replay','lesson',id,'{"observation":"相关（小样本，非因果）"}',0.3,
     expires_at, created_at)`；
  f) `tl = content_item_timeline(id)`：`ok is True`；`tl["item"]["id"] == id`；`{e["type"] for e in tl["events"]}
     == set(EVENT_TYPES)`；非 None 的 `at` 解析成 epoch 后非降序；最后一条是 `type=="reply"` 且 `at is None`、`sent is False`；
     `review` 事件 `passed is True`；`distribution` 事件 `platform=="xiaohongshu"` 且 `url` 非空；`metrics` 事件
     `status=="ok"`；`note` 事件 `kind=="lesson"` 且 `note` 是 dict；
     `counts == {"events": len(events), "comments": 2, "replies": 2, "distributions": 1, "metrics": 1, "notes": 1}`；
  g) `content_item_timeline("probe-loop-replay")` 的 `item["id"] == id` 且 `events` 与 f) 相同。
- `acc-cvl-replay-2`：
  a) 新库 `content_item_create(title="空链探针", slug="probe-loop-replay-empty")`（停在 idea）→
     `tl = content_item_timeline(id)`：`ok is True`、`len(events)==1`、`events[0]["type"]=="created"`、
     `counts == {"events":1,"comments":0,"replies":0,"distributions":0,"metrics":0,"notes":0}`、`truncated is False`；
  b) `content_item_timeline("no-such-item")` → `ok is False`、`error=="not_found"`。

### 6. 验收环境

- 判据在 worktree 根目录（runCwd）执行：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/<file>`。
- 全量：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests`（CI 同款口径，从仓库根跑）。
- selfcheck：`mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py`。
- 不联网；不需要任何平台登录态 / cookie / CDP。

## 取舍

- **为什么一个工具而不是 `content_item_get` 加字段**：`content_item_get` 是「当前状态快照」（单对象、M1 契约，
  下游已在用），回放是「事件流」且要跨 6 张表；分开放不破坏既有返回形状，也让回放可单独 limit 截断。
- **为什么不落「事件表」在写路径上追加**：那要改 M1–M7 全部写路径并回填历史数据；当前 6 张表已带时间列，读时
  投影零迁移、永远和台账一致（与 M6/M8「不另起队列表」同一取舍）。
- **为什么 `at=None` 的草稿也进回放**：评论互动链里「已经写了草稿还没发」正是运营者要看的中间态；给它
  `at=None` 排最后而不是编一个假时间。
- **为什么 `_epoch` 归一化而不是直接字符串排序**：`content_items.created_at` 可能是 SQLite `CURRENT_TIMESTAMP`
  的 `YYYY-MM-DD HH:MM:SS`（无时区），而 `metrics_snapshots.fetched_at` 等是带 `+00:00` 的 ISO 串；按字面排
  会得出「同一天 SQLite 格式永远早于 ISO 格式」的错序。归一化后在跨格式下也按真实时刻排。
- **为什么 counts 不受 limit 截断**：limit 只是防上下文爆掉的显示上限；「这条内容一共有多少评论/回复/快照」
  必须仍是全量，否则复盘会误判。
- **为什么 `reply_log` 不进回放**：它的每条 action 与 comment/reply 事件重复（drafted → reply 草稿、sent →
  reply 已发），且含被拒（rate_limited / blocked_review）的审计噪声；回放回答「发生了什么」，审计回答「为什么」。

## 验证

1. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_replay.py mcp-server/tests/test_content_loop_replay_tool.py mcp-server/tests/test_hosted_surface.py`
2. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` → 全量绿
3. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`
4. `openspec validate add-video-loop-replay --strict` → valid
5. `node <paas-tide-pump>/scripts/check-product-blueprint.mjs --root . --strict product-blueprints/caas-video-loop.yaml` → OK（10 stories, version 8）
6. `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_loop_replay.py all` → 2 个 `PROBE OK`