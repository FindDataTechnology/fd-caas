# flow state for add-video-operator-inbox

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户「好的，做吧」（采纳上轮建议里「先做 M7 之后的审片队列/可见面」这一项）：立第 8 个里程碑
  M8（闸口待办读面）。目标契约取 caas-video-loop v7 新增的 us-cvl-operator-inbox
  （acc-cvl-inbox-1 / acc-cvl-inbox-2）：inbox_list(limit) 只读聚合四组（review=produced /
  confirm=reviewed / reply=pending_review 带最新未发送 out 草稿 / escalated=escalated）+ 全量 counts；
  空台账全 0 不抛错；调用前后所有表行数不变；非法 limit → invalid_limit。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（M1-M6，全部已立已推）：
  M1 add-video-content-loop（127178e）；M2 add-video-content-attribution（607579a）；
  M3 video-studio-roles + video-studio-fleet（fleet-packs，1432b2a）；
  M4 add-video-engagement-fetch（a6cc16c）；M5 add-video-edit-loop（e9d18a7）；
  M6 add-video-reply-gate（9506253）；M7 add-video-review-gate（1f1f589）。
  蓝图剩余 draft 故事：us-cvl-fleet-cadence（等 fleet manifest 上架拿 packId 后再立；本 change 不动）。

## 台账

- change id: add-video-operator-inbox（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-operator-inbox-wt
  （branch drive/add-video-operator-inbox，叠在 drive/add-video-review-gate 1f1f589 上；
  链：1f1f589 ← 9506253 ← e9d18a7 ← a6cc16c ← 607579a ← 127178e）
- 蓝图: product-blueprints/caas-video-loop.yaml（v7，2026-12-25，新增 ready 故事 us-cvl-operator-inbox 并挂本 change；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-operator-inbox（2 场景，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡 + merge 占位）：1.1 content_loop/inbox.py + 单测 / 1.2 tools/content_loop.py inbox_list +
  登记面 + 工具层测试 / **1.3 故事探针 `mcp-server/scripts/story_probe_operator_inbox.py`（终端 implement 卡）** /
  2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户 2026-12-25 晚「不用实测，继续迭代」）。
- 非目标（留后续）：新待办表 / 新状态、自动审批与自动判定、inbox 的网页/看板视图（facet 后续）、
  fleet cadence、真实分发/抓取。
## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M8 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/inbox.py` 复用 M12 既有实现（只读四组聚合 + 全量 counts + lead 标记）；
  `tools/content_loop.py` 新增 `inbox_list(limit=20)`（`invalid_limit` → `{ok:false, error, allowed:"1..100"}`，
  成功 `{ok:true, generated_at, limit, **build_inbox}`）；`main.py` + `tool-surface.json` 登记 `inbox_list`
  （stdio 46 / hosted 23）；`tests/test_content_loop_inbox.py`、`tests/test_content_loop_inbox_tool.py`、
  `scripts/story_probe_operator_inbox.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 12 passed；2 个 PROBE OK；selfcheck OK；openspec strict valid）。
