# Tasks: add-video-content-attribution

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 归因 v0（lessons-attribution）

- [ ] T1.1 `mcp-server/mcp_server/content_loop/attribution.py`：`PUBLISHED_STATUSES` / `METRIC_KEYS` /
  `RELATED_PHRASE`、`select_eligible_items(conn, min_days=2)`、`derive_lessons(conn, min_items=3,
  min_days=2, ttl_days=30, now=None)`（样本门 `insufficient_sample` + 规则 A 平台 / B 头部 / C 评论量 +
  `ON CONFLICT(id) DO UPDATE`）、`list_lessons(conn, content_item_id=None, valid_only=True, limit=50, now=None)`；
  新增 `mcp-server/tests/test_content_loop_attribution.py`。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_attribution.py`。
- [ ] T1.2 工具面 +2：`mcp-server/mcp_server/tools/content_loop.py` 追加 `lessons_derive(min_items=3,
  min_days=2, ttl_days=30)` / `lessons_list(content_item_id=None, valid_only=True, limit=50)`；
  `main.py` 进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加 2 个；
  `tests/test_hosted_surface.py`（stdio 38 → 40）+ `tests/test_content_loop_attribution_tools.py`。
  验证：`test_content_loop_attribution_tools.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [ ] T1.3 故事探针 `mcp-server/scripts/story_probe_content_attribution.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI，独立临时 VAAS_DB_PATH → init_schema →
  经 `mcp_server.tools.content_loop` 真实路径断言 acc-cvl-lessons-1 / acc-cvl-lessons-2（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_attribution.py all` → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-content-attribution --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿（基线 713 passed, 25 skipped）、
  故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。