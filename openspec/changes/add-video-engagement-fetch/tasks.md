# Tasks: add-video-engagement-fetch

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 抓取层（engagement-fetch）

- [x] T1.1 `mcp-server/mcp_server/content_loop/fetchers.py`：常量 `FETCH_PLATFORMS = ("xiaohongshu", "douyin")` /
  `ENABLE_ENV = "VAAS_PLATFORM_FETCH"` / `COOKIE_DIR_ENV = "VAAS_COOKIE_DIR"` / `ACCOUNT_FILES`；
  `FetchError(code, message, details)`；`fetch_enabled(env=None)`、`default_cookie_dir()`、
  `account_file(platform, cookie_dir=None)`、`load_account(platform, cookie_dir=None)`（`login_required`）、
  `get_transport()` / `set_transport(fn)`、`_default_transport`（懒 import patchright）、
  `fetch_comments(platform, url, *, limit=20, cursor=None, transport=None, cookie_dir=None, enabled=None)`、
  `fetch_metrics(platform, url, *, transport=None, cookie_dir=None, enabled=None)`（三道门 → transport →
  `{ok, platform, url, kind, raw}` / `{ok:false, error, message}` 不抛异常）；
  新增 `mcp-server/tests/test_content_loop_fetchers.py`（假 transport / tmp cookie 目录 / monkeypatch env）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_fetchers.py`。
- [x] T1.2 工具面 +2：`mcp-server/mcp_server/tools/content_loop.py` 追加 `engagement_fetch(content_item_id,
  platform, url=None, limit=20)`（`not_found` / `missing_post_url` / 走 `engagement_collect` 同路径 →
  `{ok, platform, url, seen, inserted, updated}`）与 `metrics_fetch(content_item_id, platform, url=None)`
  （走 `metrics_collect`，`source="fetch:<platform>"` → `{ok, snapshot_id, metrics, status}`）；
  `main.py` 进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加 2 个；
  `tests/test_hosted_surface.py`（stdio 40 → 42）+ `tests/test_content_loop_fetch_tools.py`。
  验证：`test_content_loop_fetch_tools.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_engagement_fetch.py`（终端 implement 卡，承接
  `acceptance.yaml` 3 条故事场景证据）：`<scenario-id | all>` CLI，独立临时 `VAAS_DB_PATH` 与
  `VAAS_COOKIE_DIR` → init_schema → 经 `mcp_server.tools.content_loop` 真实路径断言
  acc-cvl-engagement-4 / acc-cvl-engagement-5 / acc-cvl-metrics-4（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_engagement_fetch.py all` → 3 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-engagement-fetch --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。

## 实现备注（2026-12-26）

- T1.1–T1.3 已在本 worktree（`drive/add-video-content-loop-impl`，叠在 M1/M12 之上）直接实现；未启用 Tide 泵。
- 实跑判据：`test_content_loop_fetchers.py` 9 passed；`test_content_loop_fetch_tools.py` 6 passed；
  `test_content_loop_fetch_tools.py + test_hosted_surface.py + test_mcp_server.py` 78 passed, 1 skipped；
  `fetchers-api-exported` / `two-fetch-tools-registered` / `story-probe-scenarios-present` OK；
  `selfcheck_surface.py` → SELFCHECK OK（hosted 23）；`story_probe_engagement_fetch.py all` → 3 个 `PROBE OK`。
- 工具面：stdio 38 → 40（content-loop 8 → 10）；hosted 仍 23。
