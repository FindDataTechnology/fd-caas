# flow state for add-video-engagement-fetch

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户「同意，就这样做」→ 本轮「继续迭代，不用实测」：按 decision_program 顺序
  立第 4 个里程碑 M4（平台真实抓取）。目标契约取 caas-video-loop v3 的
  us-cvl-engagement-collect（acc-cvl-engagement-4 / -5）与 us-cvl-metrics-snapshot（acc-cvl-metrics-4）：
  engagement_fetch / metrics_fetch 两个本地工具，默认关（VAAS_PLATFORM_FETCH），复用
  fd-vaas-login cookie 登录态，transport 可注入，抓到 raw 后走 M1 既有归一化 + 落库路径。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（每个里程碑 = 一个 change）：
  M1 add-video-content-loop（content_item 台账 + 评论/指标采集落库面，已立，dry-run 通过，待派发）；
  M2 add-video-content-attribution（归因 v0 → content_notes lessons 回喂选题，已立，dry-run 通过）；
  M3 视频工作室团队模板（fleet-packs：video-studio-roles 岗位包 + video-studio-fleet 模板，
  commit 1432b2a，分支 drive/add-video-studio-fleet，已推送；roles manifest 已铸，fleet manifest 待 roles 上架拿 packId 后再铸）；
  M4 add-video-engagement-fetch（本 change：小红书/抖音真实抓取，env-gated + fd-vaas-login 登录态 + 可注入 transport）；
  M5 add-video-edit-loop（剪辑环：EDL + ffmpeg 四工具，P1）；
  M6 add-video-reply-gate（回复草稿/审核队列/reply-policy/发送确认闸，P1）。

## 台账

- change id: add-video-engagement-fetch（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-engagement-fetch-wt
  （branch drive/add-video-engagement-fetch，叠在 drive/add-video-content-attribution 607579a 上，
  再往上是 drive/add-video-content-loop 127178e）
- 蓝图: product-blueprints/caas-video-loop.yaml（v3，2026-12-25，us-cvl-engagement-collect 加
  acc-cvl-engagement-4/-5、us-cvl-metrics-snapshot 加 acc-cvl-metrics-4，两故事 links.changes 追加本 change；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-engagement-collect / us-cvl-metrics-snapshot（3 场景，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡 + merge 占位）：1.1 fetchers.py + 单测 / 1.2 工具面 +2 + 登记 /
  **1.3 故事探针 `mcp-server/scripts/story_probe_engagement_fetch.py`（终端 implement 卡）** / 2.1 review / 3.1 verify。
- 6 张卡（含 merge）全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户 2026-12-25 晚「不用实测，继续迭代」）。

## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M4 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/fetchers.py`（env 开关 `VAAS_PLATFORM_FETCH`、cookie 目录 `VAAS_COOKIE_DIR`、
  `FetchError`、可注入 transport、`fetch_comments`/`fetch_metrics`）；`tools/content_loop.py` +
  `main.py` + `tool-surface.json` 登记 `engagement_fetch`/`metrics_fetch`（stdio 40 / hosted 23）；
  `tests/test_content_loop_fetchers.py`、`tests/test_content_loop_fetch_tools.py`、
  `scripts/story_probe_engagement_fetch.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 15 passed；3 个 PROBE OK；selfcheck OK）。
