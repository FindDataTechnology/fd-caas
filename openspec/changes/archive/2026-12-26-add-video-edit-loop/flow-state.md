# flow state for add-video-edit-loop

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户「同意，就这样做」→ 本轮「继续迭代，不用实测」：按 decision_program 顺序
  立第 5 个里程碑 M5（剪辑环）。目标契约取 caas-video-loop v4 的 us-cvl-edit-edl
  （acc-cvl-edit-1 / acc-cvl-edit-2）：edit_plan 把词级逐字稿变成 EDL JSON（cuts 带 reason、
  captions ≤16 字、grade/audio 参数、checks），edit_render 按 keep 区间 ffmpeg trim+concat
  出片（每段 30ms 音频淡入淡出）、逐切点 checks + 时长偏差 ≤0.2s 自检、同 EDL 可复现。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（每个里程碑 = 一个 change）：
  M1 add-video-content-loop（content_item 台账 + 评论/指标采集落库面，已立，dry-run 通过，待派发）；
  M2 add-video-content-attribution（归因 v0 → content_notes lessons 回喂选题，已立，已推 607579a）；
  M3 视频工作室团队模板（fleet-packs：video-studio-roles 岗位包 + video-studio-fleet 模板，
  commit 1432b2a，分支 drive/add-video-studio-fleet，已推送；roles manifest 已铸，fleet manifest 待 roles 上架拿 packId 后再铸）；
  M4 add-video-engagement-fetch（小红书/抖音真实抓取，env-gated + fd-vaas-login 登录态 + 可注入 transport，已推 a6cc16c）；
  M5 add-video-edit-loop（本 change：EDL JSON 契约 + edit_plan / edit_render，P1）；
  M6 add-video-reply-gate（回复草稿/审核队列/reply-policy/发送确认闸，P1）。

## 台账

- change id: add-video-edit-loop（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-edit-loop-wt
  （branch drive/add-video-edit-loop，叠在 drive/add-video-engagement-fetch a6cc16c 上，
  再往上是 drive/add-video-content-attribution 607579a / drive/add-video-content-loop 127178e）
- 蓝图: product-blueprints/caas-video-loop.yaml（v4，2026-12-25，us-cvl-edit-edl 由 draft 升 ready 并挂本 change；
  机检 `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-edit-edl（2 场景，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡 + merge 占位）：1.1 content_loop/edit.py + 单测 / 1.2 tools/edit.py + 登记 /
  **1.3 故事探针 `mcp-server/scripts/story_probe_edit_loop.py`（终端 implement 卡）** / 2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（本机泵 disabled + 用户 2026-12-25 晚「不用实测，继续迭代」）。
- 非目标（留后续）：edit_transcribe（ASR，P2）、grade LUT / BGM 混音实现、字幕烧录（v0 为 sidecar srt）、
  按拍剪 / 镜头卡库 / 剪映草稿导出（P2）、M6 回复闸。

## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M5 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/edit.py`（EDL JSON 契约 v1 + 纯函数剪辑计划 + validate_edl + 真 ffmpeg `render_edl`）；
  `tools/edit.py` 新增 `edit_plan()` / `edit_render()`；`main.py` + `tool-surface.json` 登记（stdio 53 /
  content-loop 23 / hosted 23）；`tests/test_content_loop_edit.py`、`test_content_loop_edit_render.py`、
  `test_content_loop_edit_tools.py`、`scripts/story_probe_edit_loop.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 30 + 3 + 7 passed；2 个 PROBE OK；selfcheck OK；openspec strict valid）。
- 环境备注：本轮跑探针时 Mac 磁盘一度写满（/System/Volumes/Data 仅剩 123Mi），清理了 3 个隔夜遗留的
  `$TMPDIR/facet-pack-*` 临时目录（约 4.2G）后恢复（可用 16Gi）；未动其他会话正在使用的临时目录。
