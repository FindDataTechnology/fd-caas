# Tasks: add-video-loop-replay

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 闭环回放（loop-replay）

- [x] T1.1 `mcp-server/mcp_server/content_loop/replay.py`：常量 `EVENT_TYPES`（created / review / distribution /
  comment / reply / metrics / note）/ `REPLAY_VERSION` / `DEFAULT_LIMIT=100` / `MIN_LIMIT=1` / `MAX_LIMIT=500`；
  `normalize_limit(limit)`（非法 → `ValueError("invalid_limit")`）；`_epoch(at)`（ISO 与 SQLite 时间串归一化）；
  `build_timeline(item_id_or_slug, limit=100)`（`store.get_item` 取 item，无 → `LookupError("not_found")`；七类事件
  按时间升序、`at=None` 排最后；`counts` 全量；`events[:limit]` + `truncated`）。
  新增 `mcp-server/tests/test_content_loop_replay.py`（SQL 夹具；空链、全链顺序与字段、混合格式排序、截断、
  slug 定位、未知 id、坏 payload）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_replay.py`。
- [x] T1.2 工具层与登记面：
  - `tools/content_loop.py` 追加 `content_item_timeline(item_id_or_slug, limit=100)`（`LookupError` →
    `{ok:false, error:"not_found"}`；`invalid_limit` → `{ok:false, error:"invalid_limit", allowed:"1..500"}`；
    成功 → `{ok:true, **build_timeline(...)}`）；
  - `main.py` 进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加它；
    `tests/test_hosted_surface.py`（stdio 50 → 51）；新增 `tests/test_content_loop_replay_tool.py`
    （走真工具造夹具 → 七类事件与 counts、未知 id、非法 limit、只读行数快照）。
  验证：`test_content_loop_replay_tool.py` + `test_content_loop_replay.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_loop_replay.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI；临时 `VAAS_DB_PATH` → init_schema →
  走真实工具路径造全链 item（审片 / 分发 / 2 评论 / 2 out 回复 1 草稿 1 已发 / 指标 / lesson）→
  `content_item_timeline()` 断言（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_loop_replay.py all` → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-loop-replay --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。
## 实现备注（2026-12-26）

- T1.1 的 `content_loop/replay.py`（`build_timeline` / `normalize_limit` / `_epoch` / 常量 / 七类事件投影 /
  `truncated` / `invalid_limit` 字面）在 M12 阶段已落盘，本 change 未改动它，只补测试；T1.2–T1.3 在本 worktree
  直接实现；未启用 Tide 泵。
- 实跑判据：`test_content_loop_replay.py` 8 passed；`test_content_loop_replay_tool.py` 8 passed；
  `test_content_loop_replay.py + test_content_loop_replay_tool.py + test_hosted_surface.py + test_mcp_server.py`
  → 80 passed, 1 skipped；`replay-api-exported` / `timeline-registered` / `story-probe-scenarios-present` grep 判据 OK；
  `selfcheck_surface.py` → SELFCHECK OK（hosted 23）；`story_probe_loop_replay.py all` → 2 个 `PROBE OK`；
  `openspec validate add-video-loop-replay --strict` → valid。
- 工具面：stdio 46 → 47（content-loop 16 → 17）；hosted 仍 23。
