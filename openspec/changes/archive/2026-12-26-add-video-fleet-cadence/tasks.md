# Tasks: add-video-fleet-cadence

> 本文件是 `tasks.yaml` 的人读投影；派发器只读 `tasks.yaml`。判据原文见 `tasks.yaml` 的 acceptance。

## tasks

### T1 舰队日节奏（fleet-cadence）

- [x] T1.1 `mcp-server/mcp_server/content_loop/cadence.py`：常量 `CADENCE_VERSION=1` /
  `FLEET_PACK_ID="C6OQ8iJdICGH9dC9uBv0EQ"` / `ROLES_PACK_ID="RrFgtQunCVzOemf4np5AWQ"` /
  `GATE_ROLES=("video-reviewer",)` / `MIN_CRON_GAP_MINUTES=30` / `KPI_SLOTS`（9 条）/ `MEMBERS`（7 岗）/
  `HANDOFF_EDGES`（6 条链）；`cron_times()`（5 段式 `M H[,H...] * * *` → 分钟数列表，非法
  `ValueError("invalid_cron")`）；`validate_cadence_contract(contract=None)`（7 项复核 → `{ok, errors,
  members, handoff_edges, gate_roles, kpi_slots, min_cron_gap_minutes, pack_ids}`）；
  `normalize_day(day=None, now=None)`（CST=UTC+8，非法 `ValueError("invalid_day")`）；
  `build_cadence_board(day=None, now=None)`（9 槽 `{key,label,role,unit,value,status,display}`，源表空 →
  `status="no_data"` / `value=None` / `display="无数据"`，源表有数据但当日 0 → `0`；缺表不抛错；只读）。
  新增 `mcp-server/tests/test_content_loop_cadence.py`（契约合法/六种坏契约、cron 解析、normalize_day、
  空库九槽 no_data、造数日九槽计数 + 边界/error 快照/混合时间格式、部分源表 0 与 no_data、缺表）。
  验证：`mcp-server/.venv/bin/python -m pytest -q mcp-server/tests/test_content_loop_cadence.py`。
- [x] T1.2 工具层与登记面：
  - `tools/content_loop.py` 追加 `fleet_cadence_contract()` 与 `fleet_cadence_board(day=None)`
    （非法 day → `{ok:false, error:"invalid_day"}`；成功 → `{ok:true, **...}`；只读）；
  - `main.py` 两个名字进 `CANONICAL_TOOLS` 与 `HOSTED_EXCLUDED`；`tool-surface.json` 的 content-loop 组加
    它们；`tests/test_hosted_surface.py`（stdio 51 → 53）；新增 `tests/test_content_loop_cadence_tool.py`
    （工具层造数、非法 day、只读行数快照、注册与计数 53）。
  验证：`test_content_loop_cadence_tool.py` + `test_content_loop_cadence.py` + `test_hosted_surface.py`，以及
  `mcp-server/.venv/bin/python mcp-server/scripts/selfcheck_surface.py` → SELFCHECK OK。
- [x] T1.3 故事探针 `mcp-server/scripts/story_probe_fleet_cadence.py`（终端 implement 卡，承接
  `acceptance.yaml` 2 条故事场景证据）：`<scenario-id | all>` CLI；临时 `VAAS_DB_PATH` → `init_schema` →
  经工具层 `fleet_cadence_contract()` / `fleet_cadence_board()` 断言（细则见 design.md §5）。
  验证：`mcp-server/.venv/bin/python mcp-server/scripts/story_probe_fleet_cadence.py all` → 2 个 PROBE OK。

### T2 审核（tide-reviewer）

- [ ] T2.1 审核岗对拍：`openspec validate add-video-fleet-cadence --strict` 0、新测试全绿、spec 每条
  Requirement 至少一条 Scenario、全量 `mcp-server/tests` 绿、故事探针 `all` 全绿。

### T3 验证（tide-verifier）

- [ ] T3.1 验证岗复跑：openspec strict、全量 pytest、hosted selfcheck、故事探针 `all` 四条判据原文绿。

## 实现备注（2026-12-26）

- 在本 worktree 直接实现 T1.1–T1.3（未启用 Tide 泵）：新建 `mcp-server/mcp_server/content_loop/cadence.py`
  （`CADENCE_VERSION=1` / `FLEET_REF` / `ROLES_REF` / `FLEET_PACK_ID` / `ROLES_PACK_ID` / `GATE_ROLES` /
  `MIN_CRON_GAP_MINUTES=30` / `DAY_TZ_OFFSET_HOURS=8`；`MEMBERS` 7 岗（含 `roles_pack`、cron 错峰 45min）/
  `HANDOFF_EDGES` 6 条单链 / `KPI_SLOTS` 9 条；`cron_times` 仅 5 段式 `M H[,H...] * * *`；
  `validate_cadence_contract` 7 项复核（成员/槽位/唯一闸位/单链/错峰/ preset+roles_pack/冻结 packId，
  支持注入契约与 `[from,to]` 边）；`normalize_day` CST 切日 + `_window_dict`；`build_cadence_board`
  9 槽逐表 `source_any` + 窗口计数（缺表不抛错、坏 JSON 跳过、只读）；时间归一化 `_epoch` naive 视为 UTC）。
- 新建 `mcp-server/mcp_server/tools/content_loop.py` 追加 `fleet_cadence_contract()` 与
  `fleet_cadence_board(day=None)`（`ValueError` 的 `invalid_day`/`invalid_now` → `{ok:false, error}`，
  其它异常不吞）；`main.py` 两处清单 + import 登记；`tool-surface.json` content-loop 组 +2。
- 新建 `tests/test_content_loop_cadence.py`、`tests/test_content_loop_cadence_tool.py`（工具层 + 只读行数
  快照 + 注册面）；`test_hosted_surface.py`（含顶部说明串与 docstring）/ `test_mcp_server.py` 计数到
  stdio **55**（content-loop 25、hosted 23；change 原文写的 51→53 是立 change 时的旧账）。
- 新建 `scripts/story_probe_fleet_cadence.py`（2 场景：`acc-cvl-fleet-1` 契约/编制复核、
  `acc-cvl-fleet-2` 空库 9 槽「无数据」→ 造数 9 槽真实计数 → 旧日不串入）。
- 实跑判据：`test_content_loop_cadence.py` 17 passed；`test_content_loop_cadence_tool.py` 6 passed；
  四文件组合（两新测试 + `test_hosted_surface.py` + `test_mcp_server.py`）→ 87 passed, 1 skipped；
  `selfcheck_surface.py` → `SELFCHECK OK（hosted）：23 工具全部 commercial`；
  `story_probe_fleet_cadence.py all` → `PROBE OK acc-cvl-fleet-1` / `PROBE OK acc-cvl-fleet-2`
  （未知参数 exit 2）；`openspec validate add-video-fleet-cadence --strict` → `Change
  'add-video-fleet-cadence' is valid`；spec 计数：fleet-cadence req=9 scen=18、unified-mcp-interface
  req=1 scen=3；蓝图机检 `node ~/finddata/paas-tide-local-wt/scripts/check-product-blueprint.mjs --root .
  --strict product-blueprints/caas-video-loop.yaml` → `✔ strict 通过`；全量 `mcp-server/tests` →
  1018 passed, 25 skipped（首轮全量 1017 passed, 1 failed：M5 的 `test_edit_tools_registered` 硬编码了
  旧计数 53，已改为正则匹配 `test_stdio_surface_is_\d+_exact` 并复跑通过）。
- 工具面：stdio 53 → 55（content-loop 23 → 25）；hosted 仍 23。
