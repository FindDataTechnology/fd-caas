# flow state for add-video-content-attribution

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户拍板「同意，就这样做」→ 本轮「继续迭代，不用实测」：按 decision_program 顺序
  立第 2 个里程碑 M2（归因 v0）。目标契约取蓝图 caas-video-loop v2 的 us-cvl-lessons-feedback：
  把 metrics_snapshots + comment_threads 聚合成 content_notes kind=lesson（带 evidence / confidence /
  sample_size，文案标「相关（小样本，非因果）」，expires_at 默认 30 天），样本不足返回
  insufficient_sample 不伪造结论；lessons_list 能在下一轮选题时读回。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（每个里程碑 = 一个 change）：
  M1 add-video-content-loop（content_item 台账 + 评论/指标采集落库面，已立，dry-run 通过，待派发）；
  M2 add-video-content-attribution（本 change：归因 v0 → content_notes lessons 回喂选题，P0）；
  M3 add-video-studio-fleet（video-studio-fleet 7 岗模板 + cast，P0/P1）；
  M4 add-video-engagement-fetch（小红书/抖音真实 fetcher，env-gated，复用 fd-vaas-login 登录态）；
  M5 add-video-edit-loop（剪辑环：EDL + ffmpeg 四工具，P1）；
  M6 add-video-reply-gate（回复草稿/审核队列/reply-policy/发送确认闸，P1）。

## 台账

- change id: add-video-content-attribution（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-content-attribution-wt
  （branch drive/add-video-content-attribution，叠在 drive/add-video-content-loop 127178e 上）
- 蓝图: product-blueprints/caas-video-loop.yaml（v2，2026-12-25，us-cvl-lessons-feedback 升 ready 并挂本 change；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-lessons-feedback（2 场景：acc-cvl-lessons-1 / acc-cvl-lessons-2，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡 + merge 占位）：1.1 attribution.py + 单测 / 1.2 工具面 +2 + 登记 /
  **1.3 故事探针 `mcp-server/scripts/story_probe_content_attribution.py`（终端 implement 卡，
  承接 acceptance.yaml 2 条故事场景证据）** / 2.1 review / 3.1 verify / merge。
- 8 张卡（含 merge）全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户在 2026-12-25 晚要求「不用实测，继续迭代」）。

## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M2 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/attribution.py`（确定性归因 v0：样本门 insufficient_sample 不写库；规则 A 平台对比 /
  B 头部内容 / C 评论量；确定性 lesson id upsert；`list_lessons`）；`tools/content_loop.py` 新增
  `lessons_derive()` / `lessons_list()`；`main.py` + `tool-surface.json` 登记（stdio 51 / content-loop 21 /
  hosted 23）；`tests/test_content_loop_attribution.py`、`tests/test_content_loop_attribution_tools.py`、
  `scripts/story_probe_content_attribution.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 13 + 4 passed；2 个 PROBE OK；selfcheck OK；openspec strict valid）。

