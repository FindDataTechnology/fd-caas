# flow state for add-video-fleet-cadence

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-26 用户「上架吧」→「继续」：video-studio-roles（RrFgtQunCVzOemf4np5AWQ v1）与
  video-studio-fleet（C6OQ8iJdICGH9dC9uBv0EQ v1）已上架 facet 市场，蓝图的最后一个 draft 故事
  us-cvl-fleet-cadence 具备升 ready 的前置（packId 已铸）。立第 10 个里程碑 M10（舰队日节奏面）：
  fleet_cadence_contract()（7 岗 / 6 handoff / gate_roles==["video-reviewer"] / 错峰 ≥30min / 9 KPI slot /
  上架 packId）+ fleet_cadence_board(day)（按 Asia/Shanghai 自然日聚合 9 槽真实计数；源表为空显示「无数据」
  而不是 0；只读）。

decision_program: >-
  2026-12-25 用户拍板方案 §6 三期路线，事件链 M1 add-video-content-loop（127178e）→
  M2 add-video-content-attribution（607579a）→ M3 video-studio-roles/fleet（fleet-packs，已上架）→
  M4 add-video-engagement-fetch（a6cc16c）→ M5 add-video-edit-loop（e9d18a7）→
  M6 add-video-reply-gate（9506253）→ M7 add-video-review-gate（1f1f589）→
  M8 add-video-operator-inbox（4ed00ae）→ M9 add-video-loop-replay（8bf4f56）→
  M10 add-video-fleet-cadence（本 change）。至此蓝图 10 条故事全部 ready 且各有 change。

## 台账

- change id: add-video-fleet-cadence（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-fleet-cadence-wt
  （branch drive/add-video-fleet-cadence，叠在 drive/add-video-loop-replay 8bf4f56 上；
  链：8bf4f56 ← 4ed00ae ← 1f1f589 ← 9506253 ← e9d18a7 ← a6cc16c ← 607579a ← 127178e）
- 蓝图: product-blueprints/caas-video-loop.yaml（v9，2026-12-26，us-cvl-fleet-cadence draft→ready 并挂本 change；
  acc-cvl-fleet-1/2 对齐已上架实况：6 条 handoff 边、9 个 KPI slot；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-fleet-cadence（2 场景，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡）：1.1 content_loop/cadence.py + 模块测试 / 1.2 tools/content_loop.py
  两个工具 + 登记面 + 工具层测试 / **1.3 故事探针 `mcp-server/scripts/story_probe_fleet_cadence.py`
  （终端 implement 卡）** / 2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户 2026-12-25 晚「不用实测，继续迭代」）。
- 非目标（留后续）：fleet 运行面真实 cron 触发（facet fleet scheduler）、跨日趋势看板、真实分发/抓取。
- 上架记录（2026-12-26 00:1x）：
  - video-studio-roles → `RrFgtQunCVzOemf4np5AWQ` v1（displayGaps=[]）
  - video-studio-fleet → `C6OQ8iJdICGH9dC9uBv0EQ` v1（displayGaps=[]）
  - 依赖生产修复（paas gitee/main 62f2b1aac5 → github 快照 ec782f6 → 镜像 facet-ec782f6）：
    ① publish tool-gate 的 live probe 对 registry 派生端点带服务 bearer（新网关 fd-mcp-gateway 兼容行
    tool_list=null 且公网 MCP 401）；② facet-kernel index.js 去掉重复 capabilityAttribution 导出。
  - fleet-packs 分支 drive/add-video-studio-fleet @ 2124b26（README 两行回填 packId + 铸出 fleet manifest）。

## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M10 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/cadence.py`（上架冻结契约镜像 + `validate_cadence_contract` + `normalize_day` +
  `build_cadence_board` 9 槽日计数）；`tools/content_loop.py` 新增 `fleet_cadence_contract()` /
  `fleet_cadence_board()`；`main.py` + `tool-surface.json` 登记（stdio 55 / content-loop 25 / hosted 23）；
  `tests/test_content_loop_cadence.py`、`tests/test_content_loop_cadence_tool.py`、
  `scripts/story_probe_fleet_cadence.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 17 + 6 passed；2 个 PROBE OK；selfcheck OK；openspec strict valid；
  蓝图机检 strict 通过；全量 1018 passed, 25 skipped）。
