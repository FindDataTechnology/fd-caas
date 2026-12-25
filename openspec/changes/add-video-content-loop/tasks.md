# Tasks: add-video-content-loop

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 台账对象（content-ledger）

- [x] T1.1 `mcp-server/mcp_server/db/database.py` 的 `init_schema` 幂等新增 5 张表
  （`content_items` / `comment_threads` / `comment_messages` / `metrics_snapshots` / `content_notes`）
  与索引；新增 `mcp-server/tests/test_content_loop_schema.py`（旧库升级不丢行 / 两次 init_schema 幂等 /
  content_items.status 默认 idea）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_schema.py`。
- [x] T1.2 新包 `mcp-server/mcp_server/content_loop/`：`state.py`（CONTENT_STATUSES /
  ALLOWED_TRANSITIONS / validate_transition，非法跃迁 ValueError 文案含当前状态与允许目标）、
  `store.py`（create_item / get_item 带 distributions / list_items / update_item 状态机校验 +
  updated_at 刷新）；新增 `tests/test_content_loop_ledger.py`。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_ledger.py`。
- [x] T1.3 `content_loop/adapters.py`：`normalize_comments` / `normalize_metrics` + `ADAPTERS`
  （xiaohongshu、douyin）+ `AdapterError`；夹具 `tests/fixtures/comments_{xiaohongshu,douyin}.json`、
  `metrics_{xiaohongshu,douyin}.json`；新增 `tests/test_content_loop_adapters.py`。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_adapters.py`。
- [x] T1.4 `content_loop/collect.py`：`upsert_comments`（(platform, platform_comment_id) 幂等 upsert，
  first_seen_at 不变）/ `list_comments` / `collect_metrics`（同日同平台 upsert，失败写
  payload.status=error + metrics=null）/ `query_metrics`；新增 `tests/test_content_loop_collect.py`。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_collect.py`。
- [x] T1.5 工具面：`mcp-server/mcp_server/tools/content_loop.py` 8 个工具 + `main.py` 注册（进
  CANONICAL_TOOLS 与 HOSTED_EXCLUDED）+ `tool-surface.json` 新增 content-loop（internal）组 +
  `tests/test_hosted_surface.py`（stdio 38 / hosted 23）+ `tests/test_content_loop_tools.py`。
  验证：`test_content_loop_tools.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.6 故事探针 `mcp-server/scripts/story_probe_content_loop.py`（终端 implement 卡，承接
  `acceptance.yaml` 9 条故事场景证据）：`<scenario-id | all>` CLI，独立临时 VAAS_DB_PATH → init_schema →
  经 `mcp_server.tools.content_loop` 真实路径断言 acc-cvl-ledger-1/2/3、acc-cvl-engagement-1/2/3、
  acc-cvl-metrics-1/2/3（断言细则见 design.md §4）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_content_loop.py all` → 9 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-content-loop --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿（基线 713 passed, 25 skipped）、
  故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。

## 实现备注（2026-12-26）

- T1.1–T1.6 已在本 worktree 直接实现（branch `drive/add-video-content-loop-impl`，叠在 M12 console
  `drive/add-video-content-console` 3f767760 上；用户「继续迭代吧」，未启用 Tide 泵、未派卡）。
- 本 worktree 的 `mcp-server/.venv` 由 `cd mcp-server && uv venv .venv --python 3.13 && uv pip install -e ".[dev]" --offline` 建立（editable 指向本 worktree）。
- 5 张表 DDL 在 M12 父提交 fc8a5840 已进 `database.py`（`content_items` / `comment_threads` /
  `comment_messages` / `metrics_snapshots` / `content_notes`，含 `status DEFAULT 'idea'`），本 change T1.1 的
  `init_schema` 幂等/旧库升级语义由 `test_content_loop_schema.py` 守。
- 实跑判据（2026-12-26，全部 `cd <this worktree>` 下原文命令）：
  `test_content_loop_schema.py` 4 passed；`test_content_loop_ledger.py` 20 passed；`test_content_loop_adapters.py`
  17 passed；`test_content_loop_collect.py` 21 passed；`test_content_loop_tools.py + test_hosted_surface.py`
  12 passed；grep 判据 `five-tables-declared` / `state-machine-exported` / `two-platforms-registered` /
  `upsert-and-error-semantics` / `eight-tools-registered` 均 OK；`selfcheck_surface.py` → SELFCHECK OK；
  `story_probe_content_loop.py all` → 9 个 `PROBE OK acc-cvl-*`（逐场景单跑 exit=0）；2.1 新测试组合 74 passed；
  `openspec validate add-video-content-loop --strict` → valid（4 spec：content-ledger 3/9、engagement-collection
  4/10、metrics-collection 4/8、unified-mcp-interface 1/3 Requirement/Scenario）；全量 `mcp-server/tests`
  801 passed, 25 skipped；M12 回归 `story_probe_console.py all` 5 个 PROBE OK；蓝图机检 strict → OK — 12 story(ies), version 11。
- 环境备注：`bash scripts/ci-local.sh` 在本机红在两处环境项（非本 change）：worktree venv 离线未装
  `patchright`（preflight 红，node publish-gate 用例子进程缺 patchright），以及 ci-local 的 `cd mcp-server && pytest tests`
  从 mcp-server cwd 收集 `test_image_edit_lane.py` 时 `from scripts import _ciyuan_image` 找不到仓根 `scripts/`
  （从仓根 `mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_image_edit_lane.py` → 13 passed）；
  其余两段（registry 一致性、Dockerfile 漂移）绿。CI 以公开仓 workflow 为准。
- T2.1 / T3.1 的判据命令已本地实跑全绿，但未派 Tide 独立 review / verify 卡（不启用泵）；合入 main 待走正常流程。