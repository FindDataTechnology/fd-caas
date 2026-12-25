# Tasks: add-video-reply-gate

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 回复闸（reply-gate）

- [x] T1.1 `mcp-server/mcp_server/content_loop/reply.py` + 表 + 默认策略文件：
  - `database.py` `init_schema` 追加 `reply_log` 表（`id/thread_id/content_item_id/platform/action/detail/created_at`
    + `idx_reply_log_time` / `idx_reply_log_thread`）；
  - `scripts/policy/reply-policy.json` 安全默认值（always_review=true / auto_ok_categories=[] /
    never_reply_categories=["spam","negative"] / lead_categories=["intent","consult"] /
    rate_limit.per_hour=10 / quiet_hours=null）；
  - `reply.py`：`CATEGORIES` / `OUTCOMES` / `DEFAULT_POLICY` / `POLICY_ENV` / `ReplyError` /
    `default_policy_path` / `load_policy` / `category_action` / `parse_now` / `utc_iso` / `in_quiet_hours` /
    `get_transport` / `set_transport` / `_default_transport`；数据辅助 `get_thread` / `insert_out_message` /
    `mark_thread_status` / `write_audit` / `count_sent_last_hour` / `merge_engagement_outcome`；
  - 新增 `mcp-server/tests/test_content_loop_reply.py`（策略/时间/静音/审计计数/建表幂等）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_reply.py`。
- [x] T1.2 工具面 +4（`mcp-server/mcp_server/tools/content_loop.py`）：
  `engagement_classify(thread_id, category, sentiment=None)`、
  `engagement_draft(thread_id, text, drafted_by="agent")`（never_reply → 标 never_reply 不建 out 消息；
  否则写 out 草稿 + 线程 pending_review + 返回 lead）、
  `engagement_reply(thread_id, message_id=None, approved_by=None, url=None, now=None)`（审批 → 静音 → 限流 →
  url → transport → 回写 + 审计）、
  `engagement_record(thread_id, outcome, note=None)`（replied/ignored/escalated + 合并 content_items.engagement）；
  `engagement_list` 输出补 `id`（若 M1 未含）；`main.py` 进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；
  `tool-surface.json` 的 content-loop 组加 4 个；`tests/test_hosted_surface.py`（stdio 44 → 48）+
  新增 `tests/test_content_loop_reply_tools.py`。
  验证：`test_content_loop_reply_tools.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_reply_gate.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI；临时 `VAAS_DB_PATH` + `VAAS_REPLY_POLICY`；
  注入假 transport；断言 acc-cvl-reply-1 / acc-cvl-reply-2（细则见 design.md §7）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_reply_gate.py all` → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-reply-gate --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。
## 实现备注（2026-12-26）

- T1.1–T1.3 已在本 worktree（`drive/add-video-content-loop-impl`，叠在 M1/M4 之上）直接实现；未启用 Tide 泵。
- 实跑判据：`test_content_loop_reply.py` 22 passed；`test_content_loop_reply_tools.py` 18 passed；
  `test_content_loop_reply.py + test_content_loop_reply_tools.py + test_hosted_surface.py + test_mcp_server.py`
  → 109 passed, 1 skipped；`reply-api-exported` / `default-policy-file-present` / `four-reply-tools-registered` /
  `story-probe-scenarios-present` grep 判据 OK；`selfcheck_surface.py` → SELFCHECK OK（hosted 23）；
  `story_probe_reply_gate.py all` → 2 个 `PROBE OK`；`openspec validate add-video-reply-gate --strict` → valid。
- 工具面：stdio 40 → 44（content-loop 10 → 14）；hosted 仍 23。
- 说明：`engagement_list` 的 thread 行来自 `SELECT * FROM comment_threads`，M1 起已带 `id`（row 主键 uuid），无需改。
