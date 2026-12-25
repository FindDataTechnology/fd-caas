# Tasks: add-video-operator-inbox

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 闸口待办（operator-inbox）

- [x] T1.1 `mcp-server/mcp_server/content_loop/inbox.py`：常量 `INBOX_VERSION` / `BUCKETS` / `DEFAULT_LIMIT=20` /
  `MIN_LIMIT=1` / `MAX_LIMIT=100` / `DEFAULT_LEAD_CATEGORIES=("intent","consult")`；
  `normalize_limit(limit)`（非 int / bool / 越界 → `ValueError("invalid_limit")`）；
  `lead_categories()`（读 M6 `reply.load_policy()` 的 `lead_categories`，异常回落默认）；
  `build_inbox(limit=20)` → `{counts, review, confirm, reply, escalated}`（四组状态过滤、排序、字段、最新未发送
  草稿、lead 标记、counts 全量）。
  新增 `mcp-server/tests/test_content_loop_inbox.py`（SQL 夹具；四组过滤/排序/字段、limit 截断、草稿选择、
  无草稿为 None、lead 与策略回落、normalize_limit）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_inbox.py`。
- [x] T1.2 工具层与登记面：
  - `tools/content_loop.py` 追加 `inbox_list(limit=20)`（`ValueError("invalid_limit")` →
    `{ok:false, error:"invalid_limit", allowed:"1..100"}`；成功 → `{ok:true, generated_at, limit, **build_inbox}`）；
  - `main.py` 进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加 `inbox_list`；
    `tests/test_hosted_surface.py`（stdio 49 → 50）；新增 `tests/test_content_loop_inbox_tool.py`
    （空库全 0 / 非法 limit / 只读前后各表行数快照相等）。
  验证：`test_content_loop_inbox_tool.py` + `test_content_loop_inbox.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_operator_inbox.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI；临时 `VAAS_DB_PATH` → init_schema →
  走真实工具路径造 A/B/C item 与 t1/t2/t3 线程 → `inbox_list()` 断言（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_operator_inbox.py all` → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-operator-inbox --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。
## 实现备注（2026-12-26）

- T1.1 的 `content_loop/inbox.py`（含 `build_inbox` / `normalize_limit` / `lead_categories` / 常量 / `invalid_limit` 字面）
  在 M12 阶段已落盘，本 change 未改动它，只补测试；T1.2–T1.3 在本 worktree 直接实现；未启用 Tide 泵。
- 实跑判据：`test_content_loop_inbox.py` 5 passed；`test_content_loop_inbox_tool.py` 7 passed；
  `test_content_loop_inbox.py + test_content_loop_inbox_tool.py + test_hosted_surface.py + test_mcp_server.py`
  → 76 passed, 1 skipped；`inbox-api-exported` / `inbox-list-registered` / `story-probe-scenarios-present` grep 判据 OK；
  `selfcheck_surface.py` → SELFCHECK OK（hosted 23）；`story_probe_operator_inbox.py all` → 2 个 `PROBE OK`；
  `openspec validate add-video-operator-inbox --strict` → valid。
- 工具面：stdio 45 → 46（content-loop 15 → 16）；hosted 仍 23。
