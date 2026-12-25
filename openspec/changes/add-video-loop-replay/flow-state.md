# flow state for add-video-loop-replay

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户「继续做吧」：立第 9 个里程碑 M9（闭环回放面）。目标契约取 caas-video-loop v8 新增的
  us-cvl-loop-replay（acc-cvl-replay-1 / acc-cvl-replay-2）：content_item_timeline(item_id_or_slug, limit)
  返回 item + 七类事件（created/review/distribution/comment/reply/metrics/note）按时间升序 +
  counts{events,comments,replies,distributions,metrics,notes} 全量 + limit 截断 truncated；
  id 与 slug 同解；未知 → not_found；空链只有 created 且各段全 0；只读。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（M1-M6，全部已立已推）：
  M1 add-video-content-loop（127178e）；M2 add-video-content-attribution（607579a）；
  M3 video-studio-roles + video-studio-fleet（fleet-packs，1432b2a）；
  M4 add-video-engagement-fetch（a6cc16c）；M5 add-video-edit-loop（e9d18a7）；
  M6 add-video-reply-gate（9506253）；M7 add-video-review-gate（1f1f589）；
  M8 add-video-operator-inbox（4ed00ae）。
  蓝图剩余 draft 故事：us-cvl-fleet-cadence（等 fleet manifest 上架拿 packId 后再立；本 change 不动）。

## 台账

- change id: add-video-loop-replay（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-loop-replay-wt
  （branch drive/add-video-loop-replay，叠在 drive/add-video-operator-inbox 4ed00ae 上；
  链：4ed00ae ← 1f1f589 ← 9506253 ← e9d18a7 ← a6cc16c ← 607579a ← 127178e）
- 蓝图: product-blueprints/caas-video-loop.yaml（v8，2026-12-25，新增 ready 故事 us-cvl-loop-replay 并挂本 change；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-loop-replay（2 场景，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡 + merge 占位）：1.1 content_loop/replay.py + 单测 / 1.2 tools/content_loop.py
  content_item_timeline + 登记面 + 工具层测试 / **1.3 故事探针 `mcp-server/scripts/story_probe_loop_replay.py`
  （终端 implement 卡）** / 2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户 2026-12-25 晚「不用实测，继续迭代」）。
- 非目标（留后续）：事件表 / 写路径回填、direction='in' 消息与 reply_log 审计行入回放、跨 item 看板、
  fleet cadence、真实分发/抓取。
## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M9 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/replay.py` 复用 M12 既有实现（只读七类事件投影 + epoch 归一化排序 + 全量 counts +
  limit 截断带 truncated）；`tools/content_loop.py` 新增 `content_item_timeline(item_id_or_slug, limit=100)`
  （`LookupError` → not_found；`invalid_limit` → `{ok:false, error, allowed:"1..500"}`；成功 `{ok:true, **data}`）；
  `main.py` + `tool-surface.json` 登记 `content_item_timeline`（stdio 47 / hosted 23）；
  `tests/test_content_loop_replay.py`、`tests/test_content_loop_replay_tool.py`、
  `scripts/story_probe_loop_replay.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 16 passed；2 个 PROBE OK；selfcheck OK；openspec strict valid）。
