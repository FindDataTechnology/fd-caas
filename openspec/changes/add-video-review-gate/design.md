# Design: add-video-review-gate

## 约束

- **不碰 M1/M2/M4/M5/M6 的既有契约**：不改 `content_items` / `comment_threads` / `comment_messages` /
  `metrics_snapshots` / `content_notes` / `reply_log` 的列定义；不新增表（审片结论存 M1 已有的
  `content_items.review` JSON 列）；不改 M1 状态机表（`produced → reviewed` 已允许）。
- **只做闸，不做判定**：审片四查（素材版权 / 字幕 / 事实断言 / 平台合规）的结论由审片位（人或智能体）
  给出，本 change 负责「结论怎么落、状态怎么推、没过闸怎么拦」。
- **老调用方零变化**：`publish_record` 的分发闸只对「存在同 slug content_item 行」的资产生效；
  没有 content_item 的历史资产（直接 assets + distribution 的旧链路）不受影响。
- **不静默忽略**：`passed=false` 必须带 `issues`（不通过必须说清问题）；`checks` 键只允许四查白名单；
  `passed=true` 但 checks 里有 False → 拒绝（自相矛盾）。
- **不抛拒绝之外的异常**：`review_submit` 与 `content_item_update` 返结构化 `{ok:false, error}`；
  `publish_record` 沿用其既有风格 `raise ValueError(...)`。
- Python 3.12+（CI）/ 3.13（本机 uv venv）；stdlib + 既有 sqlite 层。

## 方案

### 1. 模块 `mcp-server/mcp_server/content_loop/review.py`

#### 常量

```python
REVIEW_CHECKS = ("copyright", "captions", "claims", "platform_policy")   # 素材版权 / 字幕 / 事实断言 / 平台合规
REVIEWED_OR_LATER = ("reviewed", "confirmed", "publishing", "published", "engaging", "analyzed", "learned")
REVIEW_VERSION = 1
REVIEWABLE_STATUSES = ("produced",)
```

#### `review` JSON 形状（落 `content_items.review`）

```json
{
  "version": 1,
  "passed": true,
  "issues": [],
  "checks": {"copyright": true, "captions": true, "claims": true, "platform_policy": true},
  "reviewer": "video-reviewer",
  "note": null,
  "reviewed_at": "2026-12-25T12:00:00+00:00"
}
```

#### 函数

```python
def review_submit(content_item_id, passed, issues=None, checks=None,
                  reviewer="agent", note=None) -> dict
```
校验（任一不满足 → 只返回 `{ok:false, error, ...}`，**不写库**）：
1. `store.get_item(content_item_id)` 找不到 → `{ok:false, error:"not_found", content_item_id}`。
2. `not isinstance(passed, bool)` → `{ok:false, error:"invalid_passed", message:"passed 必须是 bool"}`。
3. `issues`：`None` → `[]`；`str` → `[str]`；`list` 元素须为 str 或 dict，否则 → `invalid_issues`；
   其他类型 → `invalid_issues`。
4. `passed is False` 且 `issues == []` → `{ok:false, error:"issues_required",
   message:"passed=false 时必须给出 issues（不通过要说清问题）"}`。
5. `checks`：`None` → `{}`；非 dict → `invalid_checks`；键不在 `REVIEW_CHECKS` → `{ok:false,
   error:"invalid_checks", allowed: list(REVIEW_CHECKS)}`；值为 bool 以外 → `invalid_checks`。
6. `passed is True` 且 `checks` 里有 `False` → `{ok:false, error:"checks_contradict_passed",
   message:"passed=true 但 checks 有未通过项"}`。
7. `item["status"] not in REVIEWABLE_STATUSES` → `{ok:false, error:"invalid_status",
   status: item["status"], allowed: list(REVIEWABLE_STATUSES)}`。

组装：
```python
review = {
    "version": REVIEW_VERSION, "passed": passed, "issues": issues, "checks": checks,
    "reviewer": reviewer, "note": note,
    "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
}
```
写库（与 M1 `tools/content_loop.py::content_item_update` 同一写路径 `store.update_item`）：
- `passed is True` → `store.update_item(content_item_id, status="reviewed", review=review)` →
  返回 `{ok:true, passed:true, status:"reviewed", review}`；
- `passed is False` → `store.update_item(content_item_id, review=review)`（状态不变，仍 `produced`）→
  返回 `{ok:true, passed:false, status:"produced", review}`。
  （若 M1 的 `store.update_item` 关键字名不同，按 `content_item_update` 的工具层调法同参适配。）

```python
def distribution_gate_error(slug) -> str | None
```
- `conn = get_connection()`；`SELECT id, status FROM content_items WHERE slug = ?`。
- 无行 → `None`（旧资产不受闸）。
- `status in REVIEWED_OR_LATER` → `None`。
- 否则返回：`f"content_item {slug} 当前状态 {status}，需先过审片闸（进入 reviewed 后才能登记分发）"`。

### 2. 工具层（`mcp-server/mcp_server/tools/content_loop.py`）

#### 新增 `review_submit`

```python
def review_submit(content_item_id, passed, issues=None, checks=None,
                  reviewer="agent", note=None) -> dict
```
薄封装：直接返回 `review.review_submit(...)`（已结构化，不抛异常）。

#### `content_item_update` 增加 reviewed 前置闸

在调用 `store.update_item` 之前：
- 若本次 `status == "reviewed"`：
  - `merged = review if review is not None else item.get("review")`（`item = store.get_item(item_id)`；
    `item` 不存在走既有 not_found 路径）；
  - `merged` 若不是 dict 或 `merged.get("passed") is not True` →
    返回 `{ok:false, error:"review_required", message:"推进到 reviewed 前必须已通过审片闸（review.passed=true）；请先调 review_submit"}`，
    **不写库**。
- 其他状态路径不变（打回 `produced` 等不受影响）。
- 注：`review` 参数既可能是 dict 也可能是 JSON 字符串（M1 既有约定）——是字符串时先 `json.loads` 再判断。

### 3. 分发登记闸（`mcp-server/mcp_server/tools/publish.py::publish_record`）

在 `asset = get_asset_by_slug(slug)` / `if not asset: raise ValueError(...)` 之后、`insert_distribution(...)` 之前：

```python
from ..content_loop.review import distribution_gate_error

gate_msg = distribution_gate_error(slug)
if gate_msg:
    raise ValueError(gate_msg)
```
- 在写副作用（`insert_distribution` / `upsert_variant` / `update_asset_stage`）**之前**抛，保证被拒时
  `distribution` 不新增行、asset stage 不变。
- 错误文案 MUST 含**当前状态**（如 `produced`）与「**需先过审片闸**」两个要素（蓝图 acc-cvl-review-2）。

### 4. 登记面

- `main.py`：`from .tools.content_loop import (... review_submit)`；`review_submit` 进 `CANONICAL_TOOLS`
  与 `HOSTED_EXCLUDED`。
- `mcp-server/tool-surface.json`：`content-loop`（level=internal）组 `tools` 追加 `review_submit`。
- `mcp-server/tests/test_hosted_surface.py`：`STDIO_TOOLS` 加 1 个 → 49；`HOSTED_TOOLS` 不变（23）。
- `mcp-server/scripts/selfcheck_surface.py` 不改。

### 5. 测试

`mcp-server/tests/test_content_loop_review.py`（tmp sqlite；helper：`content_item_create` → 沿
`scripted → produced` 推进）：

- `review_submit` 通过：`passed=True, checks={四查全 True}, reviewer="rv"` → `ok True, status "reviewed"`；
  `content_item_get` 的 `status == "reviewed"`、`review["passed"] is True`、`review["reviewer"] == "rv"`、
  `review["checks"]["copyright"] is True`。
- `review_submit` 不通过：`passed=False, issues=["字幕错字"]` → `ok True, passed False, status "produced"`；
  `content_item_get` 的 `status == "produced"`、`review["passed"] is False`、`review["issues"] == ["字幕错字"]`。
- 非法入参：`passed="yes"` → `invalid_passed`；`passed=False` 无 issues → `issues_required`；
  `checks={"bogus": True}` → `invalid_checks`（`allowed` 含四查名）；
  `passed=True` 且 `checks={"captions": False}` → `checks_contradict_passed`；
  状态为 `scripted` 的 item 调 `review_submit` → `invalid_status`（allowed `["produced"]`）；
  未知 id → `not_found`。以上均不写库（`content_item_get` 的 status/review 不变）。
- `distribution_gate_error`：`produced` → 文案含 `produced` 与「需先过审片闸」；`scripted` 同样拒；
  `reviewed` / `confirmed` → None；不存在的 slug → None。

`mcp-server/tests/test_content_loop_review_gate.py`（`content_item_update` 旁路 + `publish_record` 闸；tmp sqlite）：

- `content_item_update` 旁路：`content_item_update(item_id, status="reviewed")`（无 review）→
  `ok False, error "review_required"`，状态仍 `produced`；`content_item_update(item_id,
  status="reviewed", review={"passed": False})` → 同样被拒；`content_item_update(item_id,
  status="reviewed", review={"passed": True})` → 成功（reviewed）。（`review` 传 JSON 字符串同判。）
- 建 content_item（slug `s1`，status `produced`）+ `insert_asset(type="video", slug="s1", stage="rendered")`；
  `publish_record("s1", "xiaohongshu", url="https://x/1")` → `pytest.raises(ValueError)`，`str(exc)` 含
  `produced` 与「需先过审片闸」；`distribution` 该 asset 0 行；asset stage 仍 `rendered`。
- 对该 item `review_submit(passed=True, checks=四查全 True)` → 再 `publish_record(...)` → 不抛、返回
  `status == "uploaded"`，`distribution` 1 行、asset stage `published`。
- 旧资产（无 content_item）：`insert_asset(slug="legacy-1")` → `publish_record("legacy-1", "douyin")`
  → 不抛、distribution 1 行。

### 6. 故事探针（卡 1.3：`mcp-server/scripts/story_probe_review_gate.py`，终端 implement 卡）

- CLI：`<scenario-id | all>`；**import mcp_server 之前**设 `VAAS_DB_PATH=<tmp>/vaas.db`，`init_schema()`；
  全部经 `mcp_server.tools.content_loop`（`content_item_create/get/update`、`review_submit`）与
  `mcp_server.tools.publish.publish_record` 走真实路径。通过打印 `PROBE OK <scenario-id>`，
  失败 `PROBE FAIL <scenario-id>: <原因>` 并 exit 1。
- helper `make_produced(slug)`：`content_item_create(title="审片探针", slug=slug)` → `content_item_update(id, status="scripted")`
  → `content_item_update(id, status="produced")`；返回 `(item_id, slug)`。
- `acc-cvl-review-1`：
  a) item A（produced）：`review_submit(idA, passed=True, checks={"copyright": True, "captions": True,
     "claims": True, "platform_policy": True}, reviewer="probe")` → `ok True, passed True, status "reviewed"`；
     `content_item_get(idA)` → `status == "reviewed"` 且 `review["passed"] is True`（结论可读）；
  b) item B（produced）：`review_submit(idB, passed=False, issues=["字幕有错别字", "第 3 秒素材版权存疑"],
     reviewer="probe")` → `ok True, passed False, status "produced"`；`content_item_get(idB)` →
     `status == "produced"`、`review["passed"] is False`、`review["issues"]` 长度 2；
  c) 打印 `PROBE OK acc-cvl-review-1`。
- `acc-cvl-review-2`：
  a) item C（produced，slug `probe-review-gate`）+ `insert_asset(type="video", slug=slug, stage="rendered")`
     （`from mcp_server.db import insert_asset`；若未 re-export → `from mcp_server.db.models import insert_asset`）；
  b) `publish_record(slug, "xiaohongshu", url="https://www.xiaohongshu.com/explore/probe-review")` MUST 抛
     `ValueError`，`str(exc)` 含 `produced` 与「需先过审片闸」；`distribution` 该 slug 0 行（SQL 查
     `SELECT COUNT(*) FROM distribution d JOIN assets a ON a.id=d.asset_id WHERE a.slug=?`）；
  c) `review_submit(idC, passed=True, checks=四查全 True)` → `ok True` → 再次 `publish_record(slug,
     "xiaohongshu", url=...)` → 不抛异常、返回 `status == "uploaded"`；`distribution` 该 slug 1 行；
  d) 打印 `PROBE OK acc-cvl-review-2`。

### 7. 验收环境

- 判据在 worktree 根（runCwd）执行；`mcp-server/.venv/bin/python`（uv 建）；
- 全量 `mcp-server/tests` 绿（基线：M1 后 713 passed / 25 skipped + M2/M4/M5/M6 的测试）；
- `openspec validate add-video-review-gate --strict` 0 警告（每条 Requirement ≤500 字符）；
- 探针：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_review_gate.py all` → 2 个 `PROBE OK`。

## 取舍

- **为什么审片闸要做两道（状态前置闸 + 分发闸）**：只拦 `publish_record`，调用方仍可把
  `status="reviewed"` 直接推过去让内容看起来已过审（污染台账状态）；只拦状态，`publish_record`
  对还在 `produced` 的内容照样能登记分发。两道都在才闭合蓝图「只有通过（passed）的内容才允许进入分发」。
- **为什么 `passed=false` 必须带 issues**：审片不通过却不写原因，等于制造一个没人能处理的死状态；
  强制带 issues 让 `review.issues` 成为可读的待修清单。
- **为什么 `checks` 用四查白名单而不是任意 dict**：蓝图 i_want 明确四查（素材版权 / 字幕 / 事实断言 /
  平台合规）；白名单让「审了哪几项」可机检，后续要做审片看板/覆盖率时不脏。
- **为什么闸只认 `content_items.slug` 对应的行，不要求一定存在**：`publish_*` 是既有的通用发布面
  （托管/本地都在用），历史资产没有 content_item；对它们加闸会破坏既有回归。新内容走 content-loop
  台账（有 slug）即自动受闸。
- **为什么 `publish_record` 抛 `ValueError` 而不是返回错误 dict**：它既有风格就是 `raise ValueError`
  （asset not found 也抛），调用方已经按异常处理；保持同一风格不引入第二种错误约定。
- **为什么 `distribution_gate_error` 放在 `content_loop/review.py` 而不是 `publish.py`**：闸的规则是
  审片闸的一部分（reviewed 状态集合、文案），审片策略只应有一处定义；`publish.py` 只 import 调用。

## 验证

1. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_review.py mcp-server/tests/test_content_loop_review_gate.py mcp-server/tests/test_hosted_surface.py`
2. `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests` → 全量绿
3. `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → `SELFCHECK OK（hosted）`
4. `openspec validate add-video-review-gate --strict` → valid
5. `node <paas-tide-pump>/scripts/check-product-blueprint.mjs --root . --strict product-blueprints/caas-video-loop.yaml` → OK（8 stories, version 6）
6. `mcp-server/.venv/bin/python mcp-server/scripts/story_probe_review_gate.py all` → 2 个 `PROBE OK`