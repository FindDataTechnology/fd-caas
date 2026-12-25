# Design: add-video-reply-gate

## 约束

- **不搬开源代码，只借机制**：creatorhub「先审后发 + 本地 MCP」、Easel「评论洞察 → 内容复盘」
  只借机制；不新增第三方依赖（stdlib + 既有 sqlite 层）。
- **不碰 M1/M2/M4/M5 的既有契约**：不改 `content_items` / `comment_threads` / `comment_messages` /
  `metrics_snapshots` / `content_notes` 的列定义；只**追加** `reply_log` 表；不改 M1 的
  `engagement_collect` / `metrics_*` 行为。`engagement_list` 的输出若缺 `id` 字段，本 change 的 1.2 卡
  在白名单内（`tools/content_loop.py`）补齐 `id`（= `comment_threads.id`），其余字段不动。
- **先审后发是硬默认**：`always_review=true`（总闸）且 `auto_ok_categories=[]`（白名单）双闸默认关；
  `auto_ok` 只在 `always_review=false 且 category ∈ auto_ok_categories` 时成立。
- **CI 不发网络请求**：发送走可注入 transport；默认 transport 只做到「登录态门 + 明说
  `reply_transport_unavailable`」，真实平台 DOM 回复属 fd-vaas-engage（P1-P2），不在本 change。
- **全量审计**：每个决策点写 `reply_log` 一行（action + detail JSON），限流拒绝也必须留行。
- **时间可注入**：`now` 参数（ISO 串 / datetime / None=UTC now）用于限流窗口与静音时段判定，
  保证测试与探针确定性。
- Python 3.12+（CI）/ 3.13（本机 uv venv）。

## 方案

### 1. 新表 `reply_log`（`mcp-server/mcp_server/db/database.py` 的 `init_schema` 追加）

```sql
CREATE TABLE IF NOT EXISTS reply_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  thread_id TEXT,
  content_item_id TEXT,
  platform TEXT,
  action TEXT NOT NULL,   -- drafted|blocked_review|never_reply|rate_limited|quiet_hours|sent|failed|missing_post_url|login_required|record
  detail JSON,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reply_log_time ON reply_log(created_at);
CREATE INDEX IF NOT EXISTS idx_reply_log_thread ON reply_log(thread_id);
```

`created_at` 一律用 `utc_iso(dt)`（`dt.astimezone(timezone.utc).isoformat(timespec="seconds")`，
形如 `2026-12-25T12:00:00+00:00`），保证同格式字符串可做字典序区间比较。

### 2. 策略文件 `scripts/policy/reply-policy.json`（默认值，随本 change 落盘）

```json
{
  "always_review": true,
  "auto_ok_categories": [],
  "never_reply_categories": ["spam", "negative"],
  "lead_categories": ["intent", "consult"],
  "rate_limit": {"per_hour": 10},
  "quiet_hours": null
}
```

### 3. 模块 `mcp-server/mcp_server/content_loop/reply.py`

#### 常量

```python
CATEGORIES = ("consult", "intent", "correction", "negative", "spam", "other")
OUTCOMES = ("replied", "ignored", "escalated")
POLICY_ENV = "VAAS_REPLY_POLICY"
STATUS_PENDING_REVIEW = "pending_review"
STATUS_NEVER_REPLY = "never_reply"
DEFAULT_POLICY = {
    "always_review": True,
    "auto_ok_categories": [],
    "never_reply_categories": ["spam", "negative"],
    "lead_categories": ["intent", "consult"],
    "rate_limit": {"per_hour": 10},
    "quiet_hours": None,
}
```

#### 错误类型

`class ReplyError(Exception)`：带 `.code`、`.message`、`.details: dict`；
code ∈ `invalid_policy` / `invalid_now` / `reply_transport_unavailable` / `reply_failed`。

#### 策略函数

```python
def default_policy_path() -> Path
```
`Path(__file__).resolve().parents[3] / "scripts" / "policy" / "reply-policy.json"`
（`reply.py` → `content_loop` → `mcp_server` → `mcp-server` → 仓根）。

```python
def load_policy(path=None) -> dict
```
- 解析顺序：显式 `path` → 环境变量 `VAAS_REPLY_POLICY` → `default_policy_path()`（存在才读）→ 只有默认值。
- 读到的 JSON 必须 dict，否则 `ReplyError("invalid_policy", ...)`；JSON 解析失败同。
- 合并：`{**DEFAULT_POLICY, **data}`；若 `data["rate_limit"]` 是 dict → 再与默认
  `{"per_hour": 10}` 浅合并。返回新 dict（不改模块常量）。
- 缺省（无文件、无 env）→ 返回 `DEFAULT_POLICY` 的拷贝。

```python
def category_action(policy, category) -> str
```
- `category in policy["never_reply_categories"]` → `"never_reply"`（**优先**）；
- 否则 `(not policy["always_review"]) and category in policy["auto_ok_categories"]` → `"auto_ok"`；
- 其余（含 `category=None`）→ `"review"`。

#### 时间与静音时段

```python
def parse_now(now=None) -> datetime
```
- `None` → `datetime.now(timezone.utc)`；`datetime` → naive 视为 UTC；`str` → `fromisoformat`（`Z` → `+00:00`），
  naive 视为 UTC；其余 / 解析失败 → `ReplyError("invalid_now")`。

```python
def utc_iso(dt) -> str
```
`dt.astimezone(timezone.utc).isoformat(timespec="seconds")`。

```python
def in_quiet_hours(policy, dt) -> bool
```
- `quiet_hours` 为 None → False。
- 形如 `{"start": "23:00", "end": "08:00"}`；用 `dt` **自身时区**的钟点 `dt.strftime("%H:%M")` 比较：
  `start ≤ end` 时 `start ≤ hm < end`；`start > end`（跨午夜）时 `hm ≥ start or hm < end`。
- 格式非法 → `ReplyError("invalid_policy", "quiet_hours ...")`。

#### 可注入 transport

```python
def get_transport()
def set_transport(fn)   # fn=None → 复位为 _default_transport
```
- 契约：`transport(platform, post_url, platform_comment_id, text, *, timeout=30) -> dict`
  （返回 dict，可含 `platform_reply_id`）。
- `_default_transport(platform, post_url, platform_comment_id, text, *, timeout=30)`：
  1. `from .fetchers import load_account, FetchError`；`load_account(platform)`（fd-vaas-login cookie，
     同 M4）——缺登录态抛 `FetchError("login_required")`（由工具层映射成 `login_required` 结构化返回）；
  2. 然后 `raise ReplyError("reply_transport_unavailable", "v0 未接入真实平台发送（fd-vaas-engage 适配器后续接入）；请用 set_transport 注入")`。

#### 数据辅助（都经 `database.get_connection()`，一次调用开一条连接、用完即关）

```python
def get_thread(conn, thread_id) -> dict | None          # SELECT * FROM comment_threads WHERE id=?
def insert_out_message(conn, thread_id, text, drafted_by) -> int   # INSERT comment_messages(direction='out', ...) → lastrowid
def mark_thread_status(conn, thread_id, status) -> None
def write_audit(conn, *, thread, action, detail=None, ts) -> int   # INSERT reply_log(...)
def count_sent_last_hour(conn, ts) -> int               # SELECT COUNT(*) FROM reply_log WHERE action='sent' AND created_at >= utc_iso(ts-3600s)
def merge_engagement_outcome(conn, content_item_id, outcome, note, ts) -> None
```
- `merge_engagement_outcome`：读 `content_items.engagement`（JSON，可能为 NULL）→ dict；
  合并 `{"last_outcome": outcome, "outcome_at": utc_iso(ts), "note": note}`（`note` 为 None 时不写该键）→
  `UPDATE content_items SET engagement=?, updated_at=? WHERE id=?`。
- `write_audit`：`detail` 为 `None` 存 NULL，否则 `json.dumps(detail, ensure_ascii=False)`；
  `thread` 为 dict 时取 `id` → thread_id、`content_item_id`、`platform`。

### 4. 工具层（`mcp-server/mcp_server/tools/content_loop.py` 追加 4 个）

所有工具：入参错/找不到 → 返回 `{ok: False, error: ...}`，**不抛异常**；`ReplyError` →
`{ok: False, error: err.code, message: err.message}`（`invalid_policy` / `invalid_now` 均可能出现在任一工具）。

```python
def engagement_classify(thread_id, category, sentiment=None) -> dict
```
- `category not in CATEGORIES` → `{ok: False, error: "invalid_category", allowed: list(CATEGORIES)}`。
- thread 不存在 → `{ok: False, error: "not_found", thread_id}`。
- `UPDATE comment_threads SET category=?, sentiment=COALESCE(?, sentiment) WHERE id=?`。
- 返回 `{ok: True, thread_id, category, sentiment}`（sentiment 回读库内值）。

```python
def engagement_draft(thread_id, text, drafted_by="agent") -> dict
```
1. thread 不存在 → `not_found`；`text` 去空白后为空 → `{ok: False, error: "empty_text"}`。
2. `policy = load_policy()`；`action = category_action(policy, thread["category"])`。
3. `action == "never_reply"` → `mark_thread_status(never_reply)`；`write_audit(action="never_reply",
   detail={"category": ..., "source": "draft"})`；返回
   `{ok: True, action: "never_reply", thread_id, status: "never_reply", message_id: None}`（**不建 out 消息**）。
4. 否则：`msg_id = insert_out_message(...)`（`approved_by`/`sent_at`/`result` 均 NULL）→
   `mark_thread_status(pending_review)`；`write_audit(action="drafted", detail={"message_id": msg_id,
   "category": thread["category"], "lead": thread["category"] in policy["lead_categories"]})`；
   返回 `{ok: True, action: "queued_for_review", thread_id, message_id: msg_id, status: "pending_review",
   lead: bool, category}`。
- 草稿 MUST NOT 触发 transport（`engagement_draft` 不发送）。

```python
def engagement_reply(thread_id, message_id=None, approved_by=None, url=None, now=None) -> dict
```
逐步（每步失败都先 `write_audit` 再返回；返回形如 `{ok: False, error: ..., ...}`）：

1. `policy = load_policy()`；`ts = parse_now(now)`；`thread = get_thread(...)`；无 → `not_found`。
2. 线程 `category` 的 `category_action == "never_reply"` → audit `never_reply`（detail
   `{"category":..., "source": "reply"}`）→ `{ok: False, error: "never_reply", thread_id, category}`。
3. 取草稿：`message_id` 给了 → `SELECT * FROM comment_messages WHERE id=? AND thread_id=? AND direction='out'
   AND sent_at IS NULL`；没给 → 该线程最新一条 `direction='out' AND sent_at IS NULL`（`ORDER BY id DESC LIMIT 1`）；
   无 → `{ok: False, error: "no_draft", thread_id}`。
4. 审批闸：`action = category_action(policy, category)`；`auto = (action == "auto_ok")`；
   - 非 auto 且 `approved_by` 为空/空白 → `write_audit(action="blocked_review", detail={"reason":
     "needs_approval", "message_id": draft["id"], "category": ...})` →
     `{ok: False, error: "needs_approval", thread_id, message_id: draft["id"], status: thread["status"], category}`。
   - auto 且 `approved_by` 空 → 记 `approved_by = "policy:auto"`。
5. 静音时段：`in_quiet_hours(policy, ts)` → audit `quiet_hours`（detail `{"message_id": ...}`）→
   `{ok: False, error: "quiet_hours", thread_id}`。
6. 限流：`per_hour = (policy.get("rate_limit") or {}).get("per_hour")`；`per_hour` 为 int 且 > 0 时
   `sent = count_sent_last_hour(conn, ts)`；`sent >= per_hour` → `write_audit(action="rate_limited",
   detail={"reason": "rate_limit", "limit": per_hour, "sent_last_hour": sent})` →
   `{ok: False, error: "rate_limit", reason: "rate_limit", limit: per_hour, sent_last_hour: sent, thread_id}`。
   **此分支 MUST NOT 调 transport、MUST NOT 改 comment_messages / comment_threads。**
7. 解析分发 url：显式 `url` → 否则该 content_item 的 `distributions` 中 `platform == thread["platform"]`
   第一条 url（复用 M1 `store.get_item` 的 `distributions` 口径：`SELECT d.platform, d.url FROM distribution d
   JOIN assets a ON a.id=d.asset_id WHERE a.slug = (SELECT slug FROM content_items WHERE id=?)`）→
   无 → audit `missing_post_url` → `{ok: False, error: "missing_post_url", thread_id}`。
8. 调 `transport = get_transport()`：`transport(thread["platform"], post_url, thread["platform_comment_id"],
   draft["text"], timeout=30)`；
   - `FetchError`（`login_required`）→ audit `login_required` → `{ok: False, error: "login_required",
     platform, account_file}`；
   - `ReplyError` → audit `failed`（detail `{"error": code, "message": ...}`）→
     `{ok: False, error: code, message}`；
   - 其他异常 → audit `failed` → `{ok: False, error: "reply_failed", message: str(exc)[:500]}`；
   - 返回非 dict → 同 `reply_failed`。
9. 成功：`UPDATE comment_messages SET sent_at=?, approved_by=?, result=? WHERE id=?`（`result` =
   `json.dumps({"status": "sent", "platform_reply_id": result.get("platform_reply_id"), "raw": result}, ensure_ascii=False)`）；
   `mark_thread_status(replied)`；`write_audit(action="sent", detail={"message_id": draft["id"],
   "platform_reply_id": result.get("platform_reply_id")})`；
   返回 `{ok: True, sent: True, thread_id, message_id: draft["id"], thread_status: "replied",
   platform_reply_id, result}`。

```python
def engagement_record(thread_id, outcome, note=None) -> dict
```
- `outcome not in OUTCOMES` → `{ok: False, error: "invalid_outcome", allowed: list(OUTCOMES)}`。
- thread 不存在 → `not_found`。
- `mark_thread_status(outcome)`；`write_audit(action="record", detail={"outcome": outcome, "note": note},
  ts=now)`；`merge_engagement_outcome(conn, thread["content_item_id"], outcome, note, ts)`；
- 返回 `{ok: True, thread_id, status: outcome}`。

### 5. 登记面

- `main.py`：`from .tools.content_loop import (...)` 追加 4 个；4 个名字进 `CANONICAL_TOOLS` 与
  `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组 `tools` 追加 4 个。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 4 个 → 48；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改。
- `engagement_list` 输出补齐 `id`（如 M1 输出未含）：在 `tools/content_loop.py` 的 `engagement_list`
  返回的每条 thread 里确保有 `"id": 行主键`。

### 6. 测试

`mcp-server/tests/test_content_loop_reply.py`（纯策略层，`VAAS_DB_PATH` 指向 tmp sqlite，`monkeypatch` env）：

- `load_policy`：无 env 无文件 → 等于 `DEFAULT_POLICY`；`VAAS_REPLY_POLICY` 指向临时 JSON
  `{"rate_limit": {"per_hour": 3}}` → 其余键仍为默认、`rate_limit.per_hour == 3`；非法 JSON → `ReplyError`
  code `invalid_policy`。
- `category_action`：默认策略下 `consult`→`review`、`spam`→`never_reply`、`negative`→`never_reply`、
  `None`→`review`；`{"always_review": False, "auto_ok_categories": ["consult"], ...}` 下 `consult`→`auto_ok`；
  同策略若 `always_review=True` → 仍 `review`；`spam` 即便在 auto_ok 里也仍 `never_reply`（never 优先）。
- `parse_now`：None 返回 aware UTC；`"2026-12-25T12:00:00+08:00"` → 对应 UTC；
  `"2026-12-25T12:00:00Z"` 可解析；非法串 → `ReplyError("invalid_now")`。
- `in_quiet_hours`：`{"start": "23:00", "end": "08:00"}`：`23:30`→True、`07:59`→True、`08:00`→False、
  `12:00`→False；`{"start": "09:00", "end": "18:00"}`：`09:00`→True、`17:59`→True、`18:00`→False；None→False。
- `init_schema` 幂等：调两次不报错且 `reply_log` 存在（`sqlite_master` 能查到）。
- `count_sent_last_hour`：插 `action='sent'` 两条（一条 created_at=ts、一条 ts-2h）+
  一条 `action='rate_limited'` → 以 ts 计只数到 1。

`mcp-server/tests/test_content_loop_reply_tools.py`（工具层，tmp sqlite；fixture：建 content_item +
`engagement_collect` 两条 canonical 评论（c1 咨询 / c2 垃圾）+ `engagement_list` 取 id + `engagement_classify`）：

- `engagement_classify`：非法 category → `invalid_category` 带 allowed；未知 thread → `not_found`；
  成功后 `engagement_list(category="consult")` 能查到。
- `engagement_draft`：consult → `action="queued_for_review"`、`status="pending_review"`、`lead is True`、
  `message_id` 为 int；`engagement_list(status="pending_review")` 恰有 1 条；
  spam → `action="never_reply"`、`message_id is None`、线程 `status == "never_reply"`；
  `comment_messages` 里 spam 线程 0 行 out 消息；空 text → `empty_text`。
- `engagement_reply`（注入假 transport，记录调用）：
  - 无 approved_by 的 consult 草稿 → `error="needs_approval"`，fake 调用 0 次，`sent_at IS NULL`；
  - spam 线程 → `error="never_reply"`；
  - `approved_by="op"` → `ok True`、`sent True`、`thread_status="replied"`、`comment_messages.sent_at`
    非 NULL、`approved_by=="op"`、fake 收到 `(platform, post_url, platform_comment_id, text)`、
    `reply_log` 有 `action='sent'` 行；
  - 无草稿线程 → `no_draft`；未知 thread → `not_found`；
  - 无分发 url 的 content_item → `missing_post_url`（需要时用新 item，无 assets/distribution 行）。
- 限流：policy 文件 `rate_limit.per_hour=1`，同一 `now` 已 sent 1 条 → 再 reply（另建线程+草稿）→
  `error="rate_limit"`、`reason="rate_limit"`、`limit==1`、`sent_last_hour==1`，fake 调用次数不增，
  `reply_log` 多一条 `action='rate_limited'` 且 detail 含 `reason=rate_limit`，新消息 `sent_at IS NULL`。
- transport 失败：fake 抛 `RuntimeError("boom")` → `error="reply_failed"`，`reply_log` 有 `action='failed'`，
  消息仍 `sent_at IS NULL`、线程仍 `pending_review`。
- 静音时段：policy `quiet_hours={"start":"23:00","end":"08:00"}` + `now` 为 `23:30`（+08:00 串）→
  `error="quiet_hours"`。
- `engagement_record`：`outcome="escalated"` → `status=="escalated"`，`content_item_get` 的
  `engagement.last_outcome=="escalated"`；非法 outcome → `invalid_outcome`。
- 注册：4 个名字在 `tools/content_loop.py` / `main.py` / `tool-surface.json`；`test_hosted_surface.py` 计数 48。

### 7. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_reply_gate.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；**import mcp_server 之前**设 `VAAS_DB_PATH=<tmp>/vaas.db`；
  每场景独立 `TemporaryDirectory`；经 `mcp_server.tools.content_loop` 工具走真实路径；注入假
  transport（`reply.set_transport(fake)`，结束时 `set_transport(None)` 复位）；`reply_log` 用
  `database.get_connection()` 直查断言。通过打印 `PROBE OK <scenario-id>`，失败 `PROBE FAIL <scenario-id>: <原因>` exit 1。
- 公共：写策略文件 `policy.json` 并设 `VAAS_REPLY_POLICY`；`content_item_create(title="探针内容")`；
  `engagement_collect(item_id, "xiaohongshu", raw={"comments": [...]})`（canonical 形状）；
  `engagement_list(content_item_id=item_id)` 取 thread id（按 `platform_comment_id` 找）。
  另用 SQL 插入 `assets` 行（slug = content_item slug）+ `distribution` 行
  （`platform="xiaohongshu"`，`url="https://www.xiaohongshu.com/explore/probe-reply"`）——与 M4 探针同法。
- `acc-cvl-reply-1`：
  a) 策略：`{"always_review": true, "auto_ok_categories": [], "never_reply_categories": ["spam","negative"],
     "lead_categories": ["consult","intent"], "rate_limit": {"per_hour": 10}}`；
  b) 采集 2 条评论：c1 文本「请问这个怎么买」、c2 文本「加V信看主页」；
     `engagement_classify(t1, "consult")`、`engagement_classify(t2, "spam")` → 均 `ok True`；
  c) `engagement_draft(t1, "你好，感谢咨询～可以看主页链接")` → `ok True`、`action=="queued_for_review"`、
     `status=="pending_review"`、`lead is True`、`message_id` 为 int；
  d) `engagement_draft(t2, "感谢关注")` → `ok True`、`action=="never_reply"`、`message_id is None`；
   e) `engagement_list(content_item_id=item_id, status="pending_review")` → 恰 1 条且是 t1；
     `engagement_list(content_item_id=item_id, status="never_reply")` → 恰 1 条且是 t2；
  f) `engagement_reply(t1, message_id=msg_id)`（无 approved_by）→ `ok False`、`error=="needs_approval"`，
     `fake.calls == []`；`engagement_reply(t2)` → `ok False`、`error=="never_reply"`，`fake.calls == []`；
  g) SQL：`SELECT COUNT(*) FROM comment_messages WHERE sent_at IS NOT NULL` == 0；
     `comment_messages` out 行只有 t1 一条草稿；`reply_log` 里存在 action 为 `drafted` / `never_reply`
     / `blocked_review` 的行；
  h) 打印 `PROBE OK acc-cvl-reply-1`。
- `acc-cvl-reply-2`：
  a) 策略：`{"always_review": true, "auto_ok_categories": [], "never_reply_categories": ["spam","negative"],
     "rate_limit": {"per_hour": 10}}`；固定 `NOW = "2026-12-25T12:00:00+00:00"`；
  b) 新建 content_item + `engagement_collect` 11 条 canonical 评论（`platform_comment_id` = p1..p11）+ assets/distribution 行；
  c) 对 p1..p10：`engagement_draft(tid, f"回复 {i}")` → `engagement_reply(tid, message_id=..., approved_by="probe", now=NOW)`
     → 每次 `ok True`、`sent True`；结束后 `fake.calls` 长度 == 10；`reply_log` 里 `action='sent'` 行 == 10；
  d) 第 11 条：`engagement_draft(...)` → msg_id；`engagement_reply(t11, message_id=msg_id, approved_by="probe", now=NOW)` →
     `ok False`、`error=="rate_limit"`、`reason=="rate_limit"`、`limit==10`、`sent_last_hour==10`；
     `fake.calls` 仍 10（**不发请求**）；`reply_log` 有 1 条 `action='rate_limited'` 且 detail 含 `"reason": "rate_limit"`；
     `comment_messages` 该 msg `sent_at IS NULL`；线程 t11 仍 `pending_review`；
  e) 打印 `PROBE OK acc-cvl-reply-2`。

### 8. 验收环境

- 判据在 worktree 根（runCwd）执行；`mcp-server/.venv/bin/python`（uv 建）；
- 全量 `mcp-server/tests` 绿（基线：M1 后 713 passed / 25 skipped + M2/M4/M5 的测试）；
- `openspec validate add-video-reply-gate --strict` 0 警告（每条 Requirement ≤500 字符）；
- 探针：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_reply_gate.py all` → 2 个 `PROBE OK`。

## 取舍

- **为什么自动回复要双闸（always_review 总闸 + auto_ok_categories 白名单）**：用户拍板 D1 是
  「先审后发，只有白名单类别才允许自动」。两个闸都默认关 → 上线零风险；将来要开自动，
  必须同时把 `always_review` 置 false 且把类别写进白名单，改一处不够——防误开。
- **为什么 `never_reply` 优先级最高**：即使有人在白名单里写了 spam（误配），never 也先拦；
  故事是「不闯祸」优先于「效率」。
- **为什么限流按 `reply_log.action='sent'` 滑窗计数，不建计数器表**：审计行就是唯一事实源，
  少一张表、不会漏记；`created_at` 统一 UTC ISO 秒精度，字典序可比。
- **为什么 `engagement_draft` 不发送、`engagement_reply` 才发送**：草稿与发送是两个决策点，
  分开后「审核队列」只是 `engagement_list(status="pending_review")` 的读面，不需要额外队列表。
- **为什么 v0 默认 transport 直接 raise `reply_transport_unavailable`**：真发评论是在平台页面上
  点回复框（需 DOM 适配，属 fd-vaas-engage 技能 / P1-P2）；本 change 把闸、队列、限流、审计、
  注入面做确定性，真实发送适配器接入时只换 transport，不动闸。
- **为什么 `now` 做成参数**：限流窗口 + 静音时段都要可测（否则 CI 在几点跑决定断言结果）。
- **为什么 `engagement_classify` 单独成工具**：M1 的 `engagement_list(category=...)` 有筛选却没有
  写入方；类别由互动位（LLM 读评论）判定后回写，这个幂等写口必须存在，reply-policy 才有输入。

## 验证

1. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_reply.py mcp-server/tests/test_content_loop_reply_tools.py mcp-server/tests/test_hosted_surface.py`
2. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` → 全量绿
3. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`
4. `openspec validate add-video-reply-gate --strict` → valid
5. `node <paas-tide-pump>/scripts/check-product-blueprint.mjs --root . --strict product-blueprints/caas-video-loop.yaml` → OK（8 stories, version 5）
6. `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_reply_gate.py all` → 2 个 `PROBE OK`