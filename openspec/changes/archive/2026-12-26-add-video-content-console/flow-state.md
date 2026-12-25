# flow state for add-video-content-console

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: done | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-26 用户「生成产物的查看和管理的窗口有吗」→ 已如实答复（facet 通用「成果」页有、视频专属窗口没有：
  facet 预览不含视频；仓里只有 .agents/skills/fd-vaas-dashboard 扫 downloads/ 目录的文件看板，不读台账）
  → 我提议 M12「视频内容管理窗口」→ 用户「做吧」。立第 12 个里程碑 M12（视频内容窗口）：fd-caas 自包含的
  台账驱动只读内容控制台——console.content_board 列表读面 + console.content_item_view 详情（成片 media_url /
  审片 / 分发 / 评论 / 指标互动率 / lessons / 时间线）+ 单页 HTML 窗口 templates/console/index.html +
  只读 HTTP 服务 console_server.py（/api/content/board|item|weekly|inbox + /media，越界 403）+
  复用 M8 build_inbox / M9 build_timeline / M11 weekly_review 口径；只读无新表、不新增 MCP 工具（stdio 55）。

decision_program: >-
  2026-12-25 用户拍板方案 §6 三期路线，事件链 M1 add-video-content-loop（127178e）→
  M2 add-video-content-attribution（607579a）→ M3 video-studio-roles/fleet（fleet-packs，已上架 v2）→
  M4 add-video-engagement-fetch（a6cc16c）→ M5 add-video-edit-loop（e9d18a7）→
  M6 add-video-reply-gate（9506253）→ M7 add-video-review-gate（1f1f589）→
  M8 add-video-operator-inbox（4ed00ae）→ M9 add-video-loop-replay（8bf4f56）→
  M10 add-video-fleet-cadence（7de97509）→ M11 add-video-metrics-system（8ddf2d6b）→
  M12 add-video-content-console（本 change）。

## 台账

- change id: add-video-content-console（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-content-console-wt
  （branch drive/add-video-content-console，叠在 drive/add-video-metrics-system 8ddf2d6b 上）
- 蓝图: product-blueprints/caas-video-loop.yaml（v11，2026-12-26，新增 ready 故事 us-cvl-content-console
  并挂本 change；12 条故事全部 ready；机检
  `node ~/finddata/paas-tide-local-wt/scripts/check-product-blueprint.mjs --root <this worktree> --strict product-blueprints/caas-video-loop.yaml`
  → OK — 12 story(ies), version 11）
- 覆盖故事: us-cvl-content-console（5 场景 acc-cvl-console-1..5，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡）：1.1 content_loop/console.py + templates/console/index.html + pyproject package-data
  + 模块测试 / 1.2 content_loop/console_server.py + HTTP 测试 / **1.3 故事探针
  `mcp-server/scripts/story_probe_console.py`（终端 implement 卡）** / 2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：**实现已落盘、待审/待合入**（2026-12-26 用户「现在就做吧」→ 本 worktree 直接实现 1.1/1.2/1.3；
  未启用 Tide 泵、未派独立 review/verify 卡）。判据实跑：新测试 20 passed（模块 11 + HTTP 9）；
  `console-api-exported` / `console-template-offline` / `console-server-routes-exported` / `console-server-cli-help` /
  `story-probe-scenarios-present` OK；`story_probe_console.py all` → 5 个 `PROBE OK`；`openspec validate --strict` valid
  （5 Requirement / 11 Scenario）；全量 `mcp-server/tests` 733 passed, 25 skipped；`selfcheck_surface.py` SELFCHECK OK；
  蓝图机检 OK — 12 story(ies), version 11。依赖读面（M1 state/store + 5 张表 DDL、M8 inbox、M9 replay、M11 metrics）
  按各自 design 的子集同 worktree 落地。
- 非目标（留后续）：写动作（审片批准 / 回复审批按钮）、facet 内嵌页面、Range 流式播放、把
  fd-vaas-dashboard 的 /dashboard 指向本控制台、图表可视化、M1–M11 的落地与实测。