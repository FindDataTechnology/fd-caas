# flow state for add-video-metrics-system

lane: deep
step1_goal: done | step2_explore: done | step3_blueprint: done | step4_change: done
step5_dispatch: pending | step6_accept: pending | step7_archive: pending | step8_next: pending

decision_goal: >-
  2026-12-26 用户「你来主导吧，反正需要指标体系，不然我们不知道怎么持续迭代啊」：M1–M10 只解决了
  「各岗交了什么数」，没有统一的指标字典、派生效果口径和「好还是坏」的基线判据，也不知道下一轮改什么。
  立第 11 个里程碑 M11（指标体系）：四层 24 指标字典 metric_dictionary()（产出 / 质量 / 效果 / 闭环，
  每个指标带定义公式、单位、粒度、窗口、来源表、归属岗位、极性、阈值策略）+ derive_effect_metrics()
  （互动率等 5 个派生率，views=0 不除零）+ evaluate_metric()（28 天滚动基线带 ±30% / 硬 floor / record_only，
  不足 28 天只记不判）+ metrics_weekly_review(anchor)（CST 自然周：九槽周合计 + 每平台互动率中位数与
  基线 + 质量三率 + 闭环两指标 + evaluations）；只读、零新表、工具 53 → 55。

decision_program: >-
  2026-12-25 用户拍板方案 §6 三期路线，事件链 M1 add-video-content-loop（127178e）→
  M2 add-video-content-attribution（607579a）→ M3 video-studio-roles/fleet（fleet-packs，已上架 v2）→
  M4 add-video-engagement-fetch（a6cc16c）→ M5 add-video-edit-loop（e9d18a7）→
  M6 add-video-reply-gate（9506253）→ M7 add-video-review-gate（1f1f589）→
  M8 add-video-operator-inbox（4ed00ae）→ M9 add-video-loop-replay（8bf4f56）→
  M10 add-video-fleet-cadence（7de97509）→ M11 add-video-metrics-system（本 change）。

## 台账

- change id: add-video-metrics-system（fd-caas）
- worktree: /Users/chengsishi/finddata/fd-caas-drive-add-video-metrics-system-wt
  （branch drive/add-video-metrics-system，叠在 drive/add-video-fleet-cadence 7de97509 上）
- 蓝图: product-blueprints/caas-video-loop.yaml（v10，2026-12-26，新增 ready 故事 us-cvl-metrics-system
  并挂本 change；11 条故事全部 ready；机检
  `node <paas>/scripts/check-product-blueprint.mjs <this worktree>/product-blueprints/caas-video-loop.yaml`
  → OK — 11 story(ies), version 10）
- 覆盖故事: us-cvl-metrics-system（5 场景 acc-cvl-metricsys-1..5，见 acceptance.yaml）
- 流程模板: 默认 tide-full（implement→review→verify→merge→closeout）
- 卡表（tasks.yaml，5 卡）：1.1 content_loop/metrics.py + 模块测试 / 1.2 tools/content_loop.py 两个工具 +
  登记面 + 工具层测试 / **1.3 故事探针 `mcp-server/scripts/story_probe_metrics_system.py`（终端 implement 卡）**
  / 2.1 review / 3.1 verify。
- 5 张卡全部声明 harness: doubao-cdp（用户约束 2026-12-25：其他通道无额度）。
- 状态：已立 change、未派发（用户 2026-12-25 晚「不用实测，继续迭代」）。
- 非目标（留后续）：facet 视图 / 值班位消费周复盘、自动周报推送、图表可视化、M11 之外的内容管理
  （add-video-content-loop 等 M1–M10）落地与实测。

## 实现落盘台账（2026-12-26）

- 实现 worktree: `/Users/chengsishi/finddata/fd-caas-drive-add-video-content-loop-impl-wt`
  （branch `drive/add-video-content-loop-impl`；M11 落在这里，不另开 worktree）。
- 状态：**实现已落盘、待审/待合入**（用户「全部做」→ 本 worktree 直接实现 1.1–1.3；未启用 Tide 泵）。
- 落盘：`content_loop/metrics.py` 复用 M12 既有实现（只读：字典 24 条 / 派生五率 / 三策略判定 / CST 自然周 /
  周复盘九槽 + effect 基线 + quality + loop + evaluations）；`tools/content_loop.py` 新增 `metric_dictionary()` 与
  `metrics_weekly_review(anchor=None)`（`invalid_day` → `{ok:false, error:"invalid_day"}`，成功 `{ok:true, **...}`）；
  `main.py` + `tool-surface.json` 登记两工具（stdio 49 / content-loop 19 / hosted 23）；
  `tests/test_content_loop_metrics.py`、`tests/test_content_loop_metrics_tool.py`、
  `scripts/story_probe_metrics_system.py`。
- 判据实跑：见 tasks.md 实现备注（新测试 27 + 6 passed；5 个 PROBE OK；selfcheck OK；openspec strict valid）。

