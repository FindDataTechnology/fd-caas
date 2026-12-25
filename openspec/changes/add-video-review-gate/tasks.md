# Tasks: add-video-review-gate

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 审片闸（review-gate）

- [x] T1.1 `mcp-server/mcp_server/content_loop/review.py`：常量 `REVIEW_CHECKS = ("copyright","captions",
  "claims","platform_policy")` / `REVIEWED_OR_LATER` / `REVIEW_VERSION = 1` / `REVIEWABLE_STATUSES = ("produced",)`；
  `review_submit(content_item_id, passed, issues=None, checks=None, reviewer="agent", note=None)`
  （校验 → review JSON → passed 推进 reviewed / fail 保持 produced 并记 issues）；
  `distribution_gate_error(slug) -> str | None`（同 slug content_item 状态不在 REVIEWED_OR_LATER → 文案含
  当前状态与「需先过审片闸」）。
  新增 `mcp-server/tests/test_content_loop_review.py`（review_submit 各路径 + distribution_gate_error 判定）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_review.py`。
- [x] T1.2 工具层与两个闸：
  - `tools/content_loop.py` 新增 `review_submit(...)` 薄封装；`content_item_update` 加 reviewed 前置闸
    （目标 status="reviewed" 时合并后的 review.passed 必须为 True，否则 `{ok:false, error:"review_required"}` 不写库）；
  - `tools/publish.py::publish_record` 在 `get_asset_by_slug` 之后、`insert_distribution` 之前调
    `distribution_gate_error(slug)`，有消息 → `raise ValueError(msg)`；
  - `main.py` 进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加 `review_submit`；
    `tests/test_hosted_surface.py`（stdio 48 → 49）；新增 `tests/test_content_loop_review_gate.py`
    （content_item_update 旁路被拒 + publish_record 未过闸被拒/过闸放行/旧资产不受闸）。
  验证：`test_content_loop_review_gate.py` + `test_content_loop_review.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_review_gate.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI；临时 `VAAS_DB_PATH` → init_schema →
  content_item_create/update 推到 produced → review_submit → publish_record 被拒/放行（细则见 design.md §6）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_review_gate.py all` → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-review-gate --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。
## 实现备注（2026-12-26）

- T1.1–T1.3 已在本 worktree（`drive/add-video-content-loop-impl`，叠在 M1/M4/M6 之上）直接实现；未启用 Tide 泵。
- 实跑判据：`test_content_loop_review.py` 9 passed；`test_content_loop_review_gate.py` 8 passed；
  `test_content_loop_review.py + test_content_loop_review_gate.py + test_hosted_surface.py + test_mcp_server.py`
  → 81 passed, 1 skipped；`review-api-exported` / `review-submit-registered` / `story-probe-scenarios-present` grep 判据 OK；
  `selfcheck_surface.py` → SELFCHECK OK（hosted 23）；`story_probe_review_gate.py all` → 2 个 `PROBE OK`；
  `openspec validate add-video-review-gate --strict` → valid。
- 工具面：stdio 44 → 45（content-loop 14 → 15）；hosted 仍 23。
- 既有测试适配：`tests/test_content_loop_tools.py` 的 `_advance_to` 推到 `reviewed` 改走 `review_submit(passed=True)`（闸生效后的预期变化）；`test_content_loop_reply_tools.py` 的注册断言改为不写死 stdio 计数。
