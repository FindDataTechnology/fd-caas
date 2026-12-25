# Design: add-video-operator-inbox

## 约束

- **只读**：`inbox_list` 不许写任何表（连 `reply_log` 的审计行都不写）——它就是一张「今天等我拍板什么」的
  读面；写操作仍走 M6/M7 既有的 `engagement_reply` / `review_submit` / `content_item_update`。
- **不新增表、不加列**：四组全部从 `content_items`（status）与 `comment_threads`（status）/
  `comment_messages`（最新未发送 out 草稿）读出来；沿用 M1/M6 已有列与状态值，不引入新状态。
- **不碰既有契约**：不改 `content_item_*` / `engagement_*` / `review_submit` / `publish_record` 的行为；
  只**追加** 1 个模块 + 1 个工具。
- **无新依赖**：stdlib + 既有 sqlite 封装（`mcp_server.db.database.get_connection`，`row_factory=sqlite3.Row`）。
- **可在 CI 与本地无登录态复现**：不发网络请求；时间只出现在 `generated_at`（不参与断言比较，断言只查
  「非空字符串」）。
- **不在本 change 范围**：自动判定/自动审批、新的状态、把 inbox 渲染成网页或看板（后续 facet 视图）、
  fleet cadence、真实分发/抓取。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/inbox.py`

常量：

```python
INBOX_VERSION = 1
BUCKETS = ("review", "confirm", "reply", "escalated")
DEFAULT_LIMIT = 20
MIN_LIMIT = 1
MAX_LIMIT = 100
DEFAULT_LEAD_CATEGORIES = ("intent", "consult")
```

#### limit 校验

```python
def normalize_limit(limit) -> int
```
- `isinstance(limit, bool)` 或 `not isinstance(limit, int)` 或 `limit < MIN_LIMIT` 或 `limit > MAX_LIMIT`
  → `raise ValueError("invalid_limit")`；否则返回 `limit`。

#### lead 判定

```python
def lead_categories() -> list[str]
```
- `from .reply import load_policy` 后 `policy.get("lead_categories")` 为 list → 返回其字符串元素；
  任何异常（模块缺失 / `invalid_policy` / 字段类型不对）→ 返回 `list(DEFAULT_LEAD_CATEGORIES)`。
  只作展示标记，绝不因策略文件坏掉让整张 inbox 失败。

#### 查询（都走 `database.get_connection()`；一次 `build_inbox` 开一条连接，用完即关）

```sql
-- review 组（confirm 组同形，status 换 'reviewed'）
SELECT id, slug, title, status, updated_at FROM content_items
 WHERE status = 'produced' ORDER BY updated_at DESC, id ASC LIMIT ?

-- reply 组：pending_review 线程 + 该线程最新一条未发送 out 草稿
SELECT t.id AS thread_id, t.content_item_id, t.platform, t.author, t.text, t.category,
       t.sentiment, t.last_seen_at,
       m.id AS message_id, m.text AS draft_text, m.drafted_by
  FROM comment_threads t
  LEFT JOIN comment_messages m ON m.id = (
        SELECT m2.id FROM comment_messages m2
         WHERE m2.thread_id = t.id AND m2.direction = 'out' AND m2.sent_at IS NULL
         ORDER BY m2.id DESC LIMIT 1)
 WHERE t.status = 'pending_review'
 ORDER BY t.last_seen_at DESC, t.id ASC LIMIT ?

-- escalated 组
SELECT id AS thread_id, content_item_id, platform, author, text, category, sentiment, last_seen_at
  FROM comment_threads WHERE status = 'escalated'
 ORDER BY last_seen_at DESC, id ASC LIMIT ?

-- 全量 counts（不受 limit 截断）
SELECT (SELECT COUNT(*) FROM content_items WHERE status = 'produced')  AS review,
       (SELECT COUNT(*) FROM content_items WHERE status = 'reviewed')  AS confirm,
       (SELECT COUNT(*) FROM comment_threads WHERE status = 'pending_review') AS reply,
       (SELECT COUNT(*) FROM comment_threads WHERE status = 'escalated')      AS escalated
```

- reply 组每行追加 `"lead": category in lead_set`；`lead_set = set(lead_categories())`。
- 排序键全部带主键二级键（`id ASC` / `thread_id ASC`），不依赖 SQLite 的隐式顺序。

```python
def build_inbox(limit=DEFAULT_LIMIT) -> dict
```
- `limit = normalize_limit(limit)`（非法 → `ValueError("invalid_limit")` 上抛给工具层映射）；
- 返回 `{"counts": {...四键 int...}, "review": [...], "confirm": [...], "reply": [...], "escalated": [...]}`
  （行用 `dict(row)` 转普通 dict）。

### 2. 工具层（`mcp-server/mcp_server/tools/content_loop.py` 追加 1 个）

```python
def inbox_list(limit=20) -> dict
```
- 调 `build_inbox(limit)`；捕获 `ValueError` 且 `str(e) == "invalid_limit"` →
  `{"ok": False, "error": "invalid_limit", "allowed": "1..100"}`；
- 成功 → `{"ok": True, "generated_at": <UTC ISO 秒级>, "limit": limit, **data}`
  （`generated_at` 用 `datetime.now(timezone.utc).isoformat(timespec="seconds")`）；
- 不抛异常（入参错也是一个结构化失败返回）。

### 3. 登记面

- `main.py`：`from .tools.content_loop import (...)` 追加 `inbox_list`；名字进 `CANONICAL_TOOLS` 与
  `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组 `tools` 追加 `inbox_list`。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 `inbox_list` → 49 → 50；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改（hosted 面没变；internal 组不出现即通过）。

### 4. 测试

`mcp-server/tests/test_content_loop_inbox.py`（模块层，tmp sqlite，`VAAS_DB_PATH` + `init_schema`；夹具用 SQL 直插，
不依赖工具层）：

- `normalize_limit`：20 → 20；0、101、-1、`"20"`、`True`、`None` 都 `ValueError("invalid_limit")`。
- 空库 `build_inbox()`：`counts == {"review":0,"confirm":0,"reply":0,"escalated":0}`，四组都 `[]`。
- 夹具：content_items 2 条 produced（updated_at 不同）/ 1 条 reviewed / 1 条 published；线程
  1 条 pending_review（2 条未发送 out 草稿 + 1 条已 sent out + 1 条 in）、1 条 pending_review 无草稿（category
  `other`）、1 条 escalated、1 条 replied、1 条 new：
  - `build_inbox(20)["counts"] == {"review":2,"confirm":1,"reply":2,"escalated":1}`；
  - review 按 updated_at 倒序；confirm 只有 reviewed 那条；published 不出现；
  - reply 带草稿那条的 `message_id` / `draft_text` / `drafted_by` 等于 id 最大的未发送草稿（`sent_at` 非空的
    不被选中，`in` 不被选中）；无草稿那条 `message_id` / `draft_text` / `drafted_by` 均为 `None` 且仍在组里；
  - `lead`：consult/intent → True，other → False；
  - escalated 只有 escalated 线程，字段齐全（`thread_id`/`content_item_id`/`platform`/`author`/`text`/`category`/
    `sentiment`/`last_seen_at`）；replied/new 不出现。
- limit 截断：3 条 produced，`build_inbox(1)` → `len(review)==1` 且 `counts["review"]==3`。
- `lead_categories`：`VAAS_REPLY_POLICY` 指向 `{"lead_categories": ["consult"]}` → consult True / intent False；
  指向坏 JSON → 回落 `["intent","consult"]` 不抛错。

`mcp-server/tests/test_content_loop_inbox_tool.py`（工具层，tmp sqlite，真走 M1/M6/M7 工具造夹具）：

- 空库 `inbox_list()` → `ok is True`、`generated_at` 是非空 str、`limit == 20`、counts 全 0、四组 `[]`。
- 非法 limit：`inbox_list(0)` / `(101)` / `("20")` / `(True)` → `ok is False`、`error == "invalid_limit"`、
  `allowed == "1..100"`。
- 只读：`content_item_create`→`content_item_update` 推到 produced；`engagement_collect`（canonical 评论）→
  `engagement_classify("consult")` → `engagement_draft` → pending_review；对 `sqlite_master` 里每张表
  `SELECT COUNT(*)` 做前后快照 → 调 `inbox_list()` → 逐表相等（`reply_log` 也不增行），且 `review` 与 `reply`
  各 1 条、`reply[0]["message_id"]` 为 int。
- 注册：`inbox_list` 出现在 `tools/content_loop.py` / `main.py` / `tool-surface.json`；
  `test_hosted_surface.py` 计数 50。

### 5. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_operator_inbox.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；**import `mcp_server` 之前**设 `VAAS_DB_PATH=<tmp>/vaas.db`；每场景独立
  `TemporaryDirectory`；经 `mcp_server.tools.content_loop` 的工具走真实路径。通过打印
  `PROBE OK <scenario-id>` 退出 0，失败打印 `PROBE FAIL <scenario-id>: <原因>` 退出 1，未知参数退出 2。
- 公共夹具（`acc-cvl-inbox-1`）：
  - A：`content_item_create(title="探针A", slug="probe-inbox-a")` → `content_item_update` `scripted` → `produced`；
  - B：同法到 `produced` → `review_submit(B, passed=True, checks=四查全 True, reviewer="probe")` → reviewed；
  - C：同法到 reviewed → `content_item_update` `confirmed` → `publishing` → `published`；
  - 在 A 上 `engagement_collect(A_id, "xiaohongshu", raw={"comments": [c1, c2, c3]})`（canonical 形状：
    `platform_comment_id` / `author` / `text` / `created_at`），`engagement_list(content_item_id=A_id)` 取 thread id：
    - t1：`engagement_classify(t1, "consult")` → `engagement_draft(t1, "感谢咨询，详情看主页～")` → pending_review；
    - t2：`engagement_classify(t2, "intent")` → `engagement_record(t2, "escalated", note="高意向")`；
    - t3：`engagement_classify(t3, "other")` → `engagement_draft(t3, "谢谢支持")` →
      `reply.set_transport(fake)` 后 `engagement_reply(t3, approved_by="probe", url="https://www.xiaohongshu.com/explore/probe-inbox")`
      → replied（结束 `set_transport(None)` 复位）。
- `acc-cvl-inbox-1`：`inbox = inbox_list()` →
  `inbox["ok"] is True`；`[x["id"] for x in inbox["review"]] == [A_id]`；`[x["id"] for x in inbox["confirm"]] == [B_id]`；
  `[x["thread_id"] for x in inbox["escalated"]] == [t2]`；`len(inbox["reply"]) == 1` 且该条 `thread_id == t1`、
  `platform == "xiaohongshu"`、`author` / `text` 等于 c1 的、`category == "consult"`、`draft_text == "感谢咨询，详情看主页～"`、
  `message_id` 为 int、`lead is True`；C 的 id 不在 review/confirm；t3 不在 reply/escalated；
  `inbox["counts"] == {"review": 1, "confirm": 1, "reply": 1, "escalated": 1}`。
- `acc-cvl-inbox-2`：
  a) 空库 `inbox_list()` → `ok is True`、`counts` 四键全 0、`review/confirm/reply/escalated` 都是 `[]`；
  b) 用工具建 1 条 produced item（A 同法）+ 1 条 pending_review 线程（`engagement_collect` → `engagement_classify(t,"consult")`
     → `engagement_draft(t,"你好")`）→ 对所有表 `SELECT COUNT(*)` 快照 → `inbox_list()` → 快照逐表相等，
     且 `counts["review"] == 1`、`counts["reply"] == 1`。
- 断言失败信息带实际值（`json.dumps(..., ensure_ascii=False)` 截断 400 字符）。

### 6. 验收环境

- 判据在 worktree 根目录（runCwd）执行：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/<file>`。
- 全量：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests`（CI 同款口径，从仓库根跑）。
- selfcheck：`mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py`。
- 不联网；不需要任何平台登录态 / cookie / CDP。

## 取舍

- **为什么不新建「待办表」**：待办是状态的投影（produced / reviewed / pending_review / escalated 四个既有
  状态），落表就要同步两份、会出现「状态变了待办没消」的漂移；读面直接查 = 永远和台账一致。
  参考 M6 design「审核队列只是读面，不需要额外队列表」的同一取舍。
- **为什么不并进 `content_item_list`**：它是单对象列表（带 campaign/status 过滤），而运营者要的是跨对象
  （content_item + 评论线程）的四组一屏；分开一个工具，语义清晰、也不改 M1 的返回结构。
- **为什么 limit 上限 100**：一屏待办超过 100 条说明闸口堵了，应分页/分批处理；上限只防误传大数把上下文撑爆。
- **为什么 `lead` 用 lead_categories 而不是另存字段**：M6 的 `engagement_draft` 已按同一策略给 `lead`
  标记，inbox 只是同一判定的一致投影；策略文件不可读时用默认 `["intent","consult"]`，宁可标错类别也不让
  整张清单 500。
- **为什么 `generated_at` 放工具层**：模块层纯查询、可确定性测试；时间戳只在工具返回里做「生成时刻」标记。

## 验证

- `openspec validate add-video-operator-inbox --strict` → valid
- `node ~/finddata/paas-tide-pump-wt/scripts/check-product-blueprint.mjs --root <wt> --strict product-blueprints/caas-video-loop.yaml` → OK（9 story，version 7）
- 新测试：`test_content_loop_inbox.py`、`test_content_loop_inbox_tool.py`、`test_hosted_surface.py` 全绿
- `selfcheck_surface.py` → SELFCHECK OK（hosted 23 不变）
- `story_probe_operator_inbox.py all` → 2 个 PROBE OK