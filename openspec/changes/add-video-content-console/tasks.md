# Tasks: add-video-content-console

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 视频内容窗口（content-console）

- [ ] T1.1 `mcp-server/mcp_server/content_loop/console.py`：常量 `CONSOLE_VERSION=1` / `DEFAULT_LIMIT=50` /
  `MAX_LIMIT=200` / `STATUS_LABELS`（10 状态中文标签）/ `PENDING_BY_STATUS`（produced→review、reviewed→confirm）；
  `normalize_limit(limit)`（None→50、>200→200、非法 `ValueError("invalid_limit")`）；`content_board(status=None,
  q=None, limit=50)`（`{version, generated_at, items, total, counts_by_status, available}`；`updated_at DESC,
  id ASC`；`platforms` 从 distribution⨝assets；空库/缺表 → available False 不抛错）；`content_item_view(
  item_id_or_slug)`（`item` 来自 M1 `store.get_item` + `review` + `distributions` + `clips`（assets 同 slug 成片→
  `media_url` / `playable`）+ `comments` 四计数 + `metrics` 每平台最新快照与 `engagement_rate`（M11
  `derive_effect_metrics`）+ `lessons` + `timeline`（M9 `replay.build_timeline`）；未知 id →
  `ValueError("not_found")`）。新增单页窗口 `mcp-server/mcp_server/templates/console/index.html`（内联 CSS/JS、
  零外链、`<video controls>` 播成片、闸口待办四格、本周复盘九槽、台账列表 + 详情）并在 `mcp-server/pyproject.toml`
  的 package-data 追加 `"templates/console/*.html"`。
  新增 `mcp-server/tests/test_content_loop_console.py`（limit 校验、board 空库/缺表/排序/过滤/limit/pending/
  platforms/counts、view 详情各段 / id 与 slug 等价 / 空链 / not_found / 越界成片不可播 / 非 ok 快照、只读行数
  不变、模板守卫与 package-data 声明）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_console.py`。
- [ ] T1.2 `mcp-server/mcp_server/content_loop/console_server.py`（stdlib `http.server` 只读服务）：
  `create_console_server(db_path=None, downloads_root=None, host="127.0.0.1", port=8766)`（写
  `VAAS_DB_PATH`/`database.DB_PATH` 与 `VAAS_DOWNLOADS_DIR`；返回 `ThreadingHTTPServer`，`server.server_address`
  可取实际端口）；路由 `/`、`/api/content/board`、`/api/content/item/<id_or_slug>`、`/api/content/weekly?anchor=`、
  `/api/content/inbox?limit=`、`/media/<relpath>`（`..` 段 / realpath 越界 → 403；不存在 → 404；整文件 200 +
  Content-Length）；未知路径 / 未知 id → 404 `{"error":"not_found"}`；非法 anchor → 400
  `{"error":"invalid_day"}`；非 GET → 405 `{"error":"method_not_allowed"}`；`main()` CLI（`--host --port --db
  --downloads`）。新增 `mcp-server/tests/test_content_loop_console_server.py`（起真服务 port=0：页面 200 与
  内容、四个 JSON 读面口径一致、404/400/405、/media 字节与头、越界 403、缺失 404、只读行数不变）。
  验证：`test_content_loop_console.py` + `test_content_loop_console_server.py` 绿，且
  `cd mcp-server && .venv/bin/python -m mcp_server.content_loop.console_server --help` 退出码 0。
- [ ] T1.3 故事探针 `mcp-server/scripts/story_probe_console.py`（终端 implement 卡，承接 `acceptance.yaml` 5 条
  故事场景证据）：`<scenario-id | all>` CLI；临时 `VAAS_DB_PATH` / `VAAS_DOWNLOADS_DIR` → `init_schema` → 造数 →
  场景 1/2 走模块读面断言，场景 3/4/5 起 `create_console_server(port=0)` 真 HTTP（`http.client` 原样发越界
  路径）断言（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_console.py all` → 5 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-content-console --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。