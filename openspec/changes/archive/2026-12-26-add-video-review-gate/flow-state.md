# flow state for add-video-review-gate

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户「那做吧」（采纳上轮建议：先立 add-video-review-gate，审片闸是分发前置、和 M1 状态机
  直接衔接）：按 decision_program 顺序立第 7 个里程碑 M7（审片闸）。目标契约取 caas-video-loop v6 的
  us-cvl-review-gate（acc-cvl-review-1 / acc-cvl-review-2）：review_submit 写 review{passed,issues,checks}
  （passed=true 推进 reviewed；passed=false 保持 produced 并记 issues）；content_item_update 推进 reviewed
  需 review.passed=true；publish_record 对同 slug 的 content_item 校验状态 ≥ reviewed，否则 ValueError
  含当前状态与「需先过审片闸」。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（M1-M6，全部已立已推）：
  M1 add-video-content-loop（content_item 台账 + 评论/指标采集落库面）；
  M2 add-video-content-attribution（归因 v0 → content_notes lessons）；
  M3 video-studio-roles + video-studio-fleet（fleet-packs，1432b2a）；
  M4 add-video-engagement-fetch（小红书/抖音真实抓取，a6cc16c）；
  M5 add-video-edit-loop（剪辑环 EDL + ffmpeg，e9d18a7）；
  M6 add-video-reply-gate（回复闸，9506253）。
  蓝图剩余 draft 故事：us-cvl-review-gate（本 change，M7）、us-cvl-fleet-cadence（等 fleet manifest 上架拿
  packId 后再立）。

## 台账

- change id: add-video-review-gate（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-review-gate-wt
  （branch drive/add-video-review-gate，叠在 drive/add-video-reply-gate 9506253 上；
  链再往上是 e9d18a7 / a6cc16c / 607579a / 127178e）
- 蓝图: product-blueprints/caas-video-loop.yaml（v6，2026-12-25，us-cvl-review-gate 由 draft 升 ready 并挂本 change；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-review-gate（2 场景，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡 + merge 占位）：1.1 content_loop/review.py + 单测 / 1.2 tools 两个闸 + 登记 /
  **1.3 故事探针 `mcp-server/scripts/story_probe_review_gate.py`（终端 implement 卡）** / 2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户 2026-12-25 晚「不用实测，继续迭代」）。
- 非目标（留后续）：审片内容的自动判定器、审片 UI/队列工具、fleet cadence、真实分发（publish_* 既有面不动）。
## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M7 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/review.py`（`REVIEW_CHECKS` 四查白名单 / `REVIEWED_OR_LATER` / `REVIEW_VERSION` /
  `REVIEWABLE_STATUSES`；`review_submit` 七步校验 → review JSON → passed 推 reviewed / fail 带 issues 留 produced；
  `distribution_gate_error(slug)` 文案含当前状态与「需先过审片闸」）；
  `tools/content_loop.py` 新增 `review_submit` 薄封装 + `content_item_update` 的 reviewed 前置闸
  （`review_required`，不写库）；`tools/publish.py::publish_record` 在 `get_asset_by_slug` 之后、
  `insert_distribution` 之前调 `distribution_gate_error(slug)` → `raise ValueError(msg)`（旧资产无 content_item 不受闸）；
  `main.py` + `tool-surface.json` 登记 `review_submit`（stdio 45 / hosted 23）；
  `tests/test_content_loop_review.py`、`tests/test_content_loop_review_gate.py`、
  `scripts/story_probe_review_gate.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 17 passed；2 个 PROBE OK；selfcheck OK；openspec strict valid）。
