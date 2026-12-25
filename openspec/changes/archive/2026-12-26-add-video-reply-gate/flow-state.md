# flow state for add-video-reply-gate

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户「继续迭代」：按 decision_program 顺序立最后一个里程碑 M6（回复闸）。目标契约取
  caas-video-loop v5 的 us-cvl-reply-policy（acc-cvl-reply-1 / acc-cvl-reply-2）：reply-policy.json
  默认先审后发（always_review=true 总闸 + auto_ok_categories=[] 白名单双闸），engagement_classify
  归类 → engagement_draft 进审核队列（spam/negative 标 never_reply）→ engagement_reply 过审批闸 /
  静音时段 / 限流（per_hour）→ 可注入 transport → reply_log 全量审计；engagement_record 记录
  replied/ignored/escalated 并回写 content_items.engagement。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（每个里程碑 = 一个 change）：
  M1 add-video-content-loop（content_item 台账 + 评论/指标采集落库面，已立，dry-run 通过，待派发）；
  M2 add-video-content-attribution（归因 v0 → content_notes lessons 回喂选题，已推 607579a）；
  M3 视频工作室团队模板（fleet-packs：video-studio-roles 岗位包 + video-studio-fleet 模板，
  commit 1432b2a，分支 drive/add-video-studio-fleet，已推送；roles manifest 已铸，fleet manifest 待 roles 上架拿 packId 后再铸）；
  M4 add-video-engagement-fetch（小红书/抖音真实抓取，env-gated + fd-vaas-login 登录态 + 可注入 transport，已推 a6cc16c）；
  M5 add-video-edit-loop（剪辑环：EDL JSON 契约 + edit_plan / edit_render，已推 e9d18a7）；
  M6 add-video-reply-gate（本 change：回复草稿/审核队列/reply-policy/限流审计，P1）。

## 台账

- change id: add-video-reply-gate（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-reply-gate-wt
  （branch drive/add-video-reply-gate，叠在 drive/add-video-edit-loop e9d18a7 上，
  链再往上是 drive/add-video-engagement-fetch a6cc16c / drive/add-video-content-attribution 607579a / drive/add-video-content-loop 127178e）
- 蓝图: product-blueprints/caas-video-loop.yaml（v5，2026-12-25，us-cvl-reply-policy 由 draft 升 ready 并挂本 change；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-reply-policy（2 场景，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡 + merge 占位）：1.1 content_loop/reply.py + reply_log 表 + 默认策略文件 + 单测 /
  1.2 tools/content_loop.py +4 工具 + 登记 / **1.3 故事探针 `mcp-server/scripts/story_probe_reply_gate.py`（终端 implement 卡）** /
  2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户 2026-12-25 晚「不用实测，继续迭代」）。
- 非目标（留后续）：真实平台回复 DOM 适配器（fd-vaas-engage，P1-P2；v0 默认 transport 明说
  reply_transport_unavailable）、回复文案 LLM 生成、私信/弹幕、审片闸（us-cvl-review-gate）、
  fleet cadence（us-cvl-fleet-cadence）。
## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M6 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/reply.py`（策略加载/合并、category_action 双闸、parse_now/utc_iso/in_quiet_hours、
  可注入 transport + `_default_transport`（登录态门 → `reply_transport_unavailable`）、get_thread /
  insert_out_message / mark_thread_status / write_audit / count_sent_last_hour / merge_engagement_outcome）；
  `db/database.py` `init_schema` 追加 `reply_log` 表 + `idx_reply_log_time` / `idx_reply_log_thread`；
  `scripts/policy/reply-policy.json`；`tools/content_loop.py` + `main.py` + `tool-surface.json` 登记
  `engagement_classify` / `engagement_draft` / `engagement_reply` / `engagement_record`（stdio 44 / hosted 23）；
  `tests/test_content_loop_reply.py`、`tests/test_content_loop_reply_tools.py`、
  `scripts/story_probe_reply_gate.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 40 passed；2 个 PROBE OK；selfcheck OK；openspec strict valid）。
