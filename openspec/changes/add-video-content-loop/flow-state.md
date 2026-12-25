# flow state for add-video-content-loop

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-25 用户拍板「同意，就这样做」：目标契约取《视频解决方案深度优化方案》§3/§4/§6 与
  《video-studio-fleet.template.draft.json》一版，逐条 = D1 评论回复先审后发（白名单才自动）/
  D2 首批平台小红书+抖音 / D3 新建 video-studio-fleet 7 岗（content-studio 留轻入口）/
  D4 剪辑环双轨（EDL+ffmpeg 剪素材 + HyperFrames 做包装）/ D5 P0 先做评论采集+数据采集+台账+归因 v0。
  世界级基准（benchmark）：GitHub 2026-12 两端单点成熟（MoneyPrinterTurbo ★150,779、video-use ★32,741、
  Easel ★5,610、xiaohongshu-mcp ★17,921、Agent-Reach ★123,531…）但无人把「成片→分发→评论→数据→
  下一轮选题」接在同一内容对象上闭环；lead_criterion = 一条真实内容 24h 内自动走完闭环零人工抄数。

decision_program: >-
  2026-12-25 用户拍板同一轮认可方案 §6 三期路线，拆成 6 个里程碑（每个里程碑 = 一个 change）：
  M1 add-video-content-loop（本 change：content_item 台账 + 评论/指标采集落库面，P0 第一段）；
  M2 add-video-content-attribution（归因 v0 → content_notes lessons 回喂选题，P0）；
  M3 add-video-studio-fleet（video-studio-fleet 7 岗模板 + cast，P0/P1）；
  M4 add-video-engagement-fetch（小红书/抖音真实 fetcher，env-gated，复用 fd-vaas-login 登录态）；
  M5 add-video-edit-loop（剪辑环：EDL + ffmpeg 四工具，P1）；
  M6 add-video-reply-gate（回复草稿/审核队列/reply-policy/发送确认闸，P1）。

## 台账

- change id: add-video-content-loop（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-wt（branch drive/add-video-content-loop）
- 蓝图: product-blueprints/caas-video-loop.yaml（v1，2026-12-25，8 stories；机检：
  `node <paas>/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml` → OK）
- 覆盖故事: us-cvl-content-item-ledger / us-cvl-engagement-collect / us-cvl-metrics-snapshot（9 场景见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，8 卡 + merge 占位）：1.1 表 / 1.2 state+store / 1.3 adapters+fixtures / 1.4 collect /
  1.5 工具面+登记 / **1.6 故事探针 `mcp-server/scripts/story_probe_content_loop.py`（终端 implement 卡，
  承接 acceptance.yaml 9 条故事场景证据）** / 2.1 review / 3.1 verify / merge。
- 派发前检查（2026-12-25）：
  - `openspec validate add-video-content-loop --strict` → valid；
  - `tide dispatch --changes add-video-content-loop --repo <wt> --cwd <wt> --fleet lane-video-loop --dry-run`
    → 0 warn，9 卡（6 implement / 1 review / 1 verify / merge 占位），base=a3a4dab；
  - fd-caas 已加 `github` remote（同 origin URL，`git@github.com:FindDataTechnology/fd-caas.git`），
    让 verifier 的 CI 判据能取到公开仓 slug；
  - launchd `cloud.finddata.tide-dispatch` 仍为 disabled（无泵进程）→ 尚未真派（wave 需泵消费）。