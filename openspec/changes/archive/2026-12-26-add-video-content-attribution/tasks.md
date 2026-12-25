# Tasks: add-video-content-attribution

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 归因 v0（lessons-attribution）

- [x] T1.1 `mcp-server/mcp_server/content_loop/attribution.py`：`PUBLISHED_STATUSES` / `METRIC_KEYS` /
  `RELATED_PHRASE`、`select_eligible_items(conn, min_days=2)`、`derive_lessons(conn, min_items=3,
  min_days=2, ttl_days=30, now=None)`（样本门 `insufficient_sample` + 规则 A 平台 / B 头部 / C 评论量 +
  `ON CONFLICT(id) DO UPDATE`）、`list_lessons(conn, content_item_id=None, valid_only=True, limit=50, now=None)`；
  新增 `mcp-server/tests/test_content_loop_attribution.py`。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_attribution.py`。
- [x] T1.2 工具面 +2：`mcp-server/mcp_server/tools/content_loop.py` 追加 `lessons_derive(min_items=3,
  min_days=2, ttl_days=30)` / `lessons_list(content_item_id=None, valid_only=True, limit=50)`；
  `main.py` 进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加 2 个；
  `tests/test_hosted_surface.py`（stdio 38 → 40）+ `tests/test_content_loop_attribution_tools.py`。
  验证：`test_content_loop_attribution_tools.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_content_attribution.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI，独立临时 VAAS_DB_PATH → init_schema →
  经 `mcp_server.tools.content_loop` 真实路径断言 acc-cvl-lessons-1 / acc-cvl-lessons-2（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_attribution.py all` → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-content-attribution --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿（基线 713 passed, 25 skipped）、
  故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。

## 实现备注（2026-12-26）

- 在本 worktree 直接实现 T1.1–T1.3（未启用 Tide 泵）：新建 `mcp-server/mcp_server/content_loop/attribution.py`
  （`PUBLISHED_STATUSES` / `METRIC_KEYS` / `RELATED_PHRASE`、`select_eligible_items`、`derive_lessons` 样本门 +
  规则 A/B/C + `ON CONFLICT(id) DO UPDATE` 幂等、`list_lessons` valid_only/limit/content_item_id 过滤、
  `engagement_rate` views<=0 → None）；`tools/content_loop.py` 追加 `lessons_derive(min_items=3, min_days=2,
  ttl_days=30)` 与 `lessons_list(content_item_id=None, valid_only=True, limit=50)`；`main.py` 三处登记；
  `tool-surface.json` content-loop 组。
- 实跑判据：`test_content_loop_attribution.py` 13 passed；`test_content_loop_attribution_tools.py` 4 passed；
  四文件组合（两新测试 + `test_hosted_surface.py` + `test_mcp_server.py`）→ 81 passed, 1 skipped；
  `attribution-api-exported` / `two-lesson-tools-registered` grep 判据 OK；`selfcheck_surface.py` →
  `SELFCHECK OK（hosted）：23 工具全部 commercial`；`story_probe_content_attribution.py all` →
  `PROBE OK acc-cvl-lessons-1` / `PROBE OK acc-cvl-lessons-2`；`openspec validate add-video-content-attribution
  --strict` → `Change 'add-video-content-attribution' is valid`；spec 计数：lessons-attribution req=4 scen=10、
  unified-mcp-interface req=1 scen=3。
- 工具面：stdio 49 → 51（content-loop 19 → 21）；hosted 仍 23。
- 说明：`derive_lessons` 返回的 `lessons[].kind` 是 note.kind（`format` / `topic`）；`list_lessons` 的 `kind`
  按 design 固定为 `"lesson"`。
