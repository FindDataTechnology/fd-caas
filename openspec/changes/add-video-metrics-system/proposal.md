---
lane: deep
stories: [us-cvl-metrics-system]
---

# Proposal: add-video-metrics-system

## Why

蓝图 `caas-video-loop` 在 M10 之后 10 条故事全部 ready 并各自挂 change，但「系统性迭代」仍缺三样东西：

1. **没有一份统一口径的指标字典**：9 个产出 KPI 槽位（`KPI_SLOTS`）只活在 M10 的 design 里，效果侧只有
   M2 归因里散落的 `engagement_rate` 定义；产出 / 质量 / 效果 / 闭环 各层有哪些指标、公式、单位、粒度、
   窗口、来源表、归属岗位、极性与阈值策略，没有一个可被工具读到、被探针校验的读面。
2. **没有「好还是坏」的判据**：`metrics_collect` 只落数字，`lessons_derive` 只按平台 / 头部 / 评论量找差异；
   没有任何地方把某个指标与它自己的历史基线比——28 天滚动基线带、硬 floor、只报数，三者混在一起；也没有
   「样本不足只记不判」的规则。
3. **没有周复盘读面**：M10 的 `fleet_cadence_board(day)` 只给单个自然日的 9 槽；运营者问「这周怎么样、
   哪里变了、下轮改什么」要把 7 天的日 board 手工相加，再把 `metrics_snapshots` 自己算一遍中位数——没有
   工具一次给出「周合计 + 平台互动率中位数 + 基线判定 + 质量 / 闭环」。

用户 2026-12-26：「你来主导吧，反正需要指标体系，不然我们不知道怎么持续迭代啊」。

本 change 是 decision_program 的第 11 个里程碑（M11，指标体系）：在 fd-caas 落只读的**指标字典 + 派生
指标 + 基线判定 + 自然周复盘**，让 `us-cvl-metrics-system` 的 5 条验收有可跑、可探针复现的判据。

不做的事：不新建表 / 不改 schema（读时投影，零迁移）；不写任何表；不联网、不读平台登录态；不 import
`cadence.py`（M10 尚未实现，避免跨 change 实现顺序耦合）；不自动触发调度或推送周报（周复盘是读面，消费方
留给 facet 视图 / 值班位 / CLI 后续接入）；不做图表可视化。

## What Changes

1. **新模块 `mcp-server/mcp_server/content_loop/metrics.py`**：
   - 常量：`METRICS_VERSION = 1`、`LAYERS`（4 层：output / quality / effect / loop）、
     `METRIC_KEYS = ("views","likes","comments","collects","shares")`、
     `DERIVED_KEYS = ("engagement_rate","like_rate","comment_rate","collect_rate","share_rate")`、
     `BASE_DAYS = 28`、`BAND = 0.30`、`RATE_ROUND = 4`、
     `PUBLISHED_STATUSES = ("published","engaging","analyzed","learned")`、
     `FLOOR_EVIDENCE = 1.0`、`FLOOR_SNAPSHOT_OK = 0.9`、`METRIC_DEFS`（24 条有序指标定义）。
   - `metric_dictionary() -> dict`：`{version, layers, metrics, counts}`；`metrics` 恰 24 条 = output 9 +
     quality 3 + effect 10（5 基础 + 5 派生）+ loop 2，每条 11 个固定字段（floor 策略另带 `floor`）；
     纯函数、不读库、返回深拷贝。
   - `derive_effect_metrics(metrics) -> dict`：canonical 五键 → 五项基础值 + 五个派生率（`views==0` → 五率全
     `None`，不除零）；缺键 / bool / 非数字 / 负数 / 非有限 → `ValueError("invalid_metrics")`。
   - `evaluate_metric(metric_key, value, *, baseline_median=None, baseline_days=0) -> dict`：按字典的
     `threshold_policy` 判 state——`record_only` → `no_policy`；`floor` → `healthy` / `alert`；
     `baseline_band` → 基线中位数 ±30% 的健康带（`baseline_days < 28` 或 median None → `no_baseline`；
     高于上界 → `above_baseline`；低于下界 → `alert`；`value is None` → `no_value`）；未知 metric →
     `ValueError("unknown_metric")`。
   - `week_window(anchor=None, now=None) -> dict`：Asia/Shanghai 自然周（周一 00:00 至下周一 00:00，左闭右开），
     返回 `{anchor, week_start, week_end, window}`；anchor 非法 → `ValueError("invalid_day")`。
   - `weekly_review(anchor=None, now=None) -> dict`：`{version, anchor, week_start, week_end, window, output,
     effect, quality, loop, evaluations}`——九槽周合计（源表无行 → `no_data` / `None` / 「无数据」）、
     每平台 `items` 与 `engagement_rate_median` 及 28 天回看基线（`baseline.median` / `baseline.days` /
     `state`）、质量三率（evidence_coverage / review_pass_rate / snapshot_ok_rate）、闭环两指标
     （snapshot_coverage / lessons_active）、`evaluations` 列表；空库不抛错；只读。
2. **本地 MCP 工具面 +2（`mcp-server/mcp_server/tools/content_loop.py`）**：
   - `metric_dictionary()` → `{ok:true, **metric_dictionary()}`；
   - `metrics_weekly_review(anchor=None)` → `{ok:true, **weekly_review(anchor=anchor)}`；非法 anchor →
     `{ok:false, error:"invalid_day"}`。
   两个工具只读、仅本地 stdio 面（进 `HOSTED_EXCLUDED`；hosted 仍 23；stdio 53 → 55，在 M10 的 53 之后）。
3. **工具面登记**：`main.py` 的 `CANONICAL_TOOLS` / `HOSTED_EXCLUDED` 加 2 个工具；`mcp-server/tool-surface.json`
   的 `content-loop` 组加它们；`tests/test_hosted_surface.py` 的 STDIO 清单与计数同步（53 → 55）。
4. **测试**：
   - `tests/test_content_loop_metrics.py`：字典结构（四层 / 24 条 / key 唯一 / 11 字段 / 九槽在 output /
     公式写明）、`derive_effect_metrics`（标准样例 / views=0 / 四类坏输入）、`evaluate_metric`（healthy /
     alert / above_baseline / no_baseline / floor / record_only / unknown / lower 极性反向）、`week_window`
     （跨年周 / 非法 anchor）、空库周复盘全 no_data 与 None、造数周九槽合计与两周不串、effect 平台中位数与
     基线（days<28 与 days=28 各一例）、quality 三率与 loop 两指标（不含过期 lesson）、只读与缺表不抛错。
   - `tests/test_content_loop_metrics_tool.py`：工具层（走真 sqlite 夹具）、非法 anchor、只读（调用前后各表
     行数不变）、注册与计数 55。
5. **故事探针**：`mcp-server/scripts/story_probe_metrics_system.py`（卡 1.3，终端 implement 卡）承接
   `acc-cvl-metricsys-1`..`acc-cvl-metricsys-5` 五条场景证据（临时 `VAAS_DB_PATH` + 真实工具 / 模块路径）。

## 里程碑

decision_program 第 11 个里程碑（M11，指标体系），叠在 M10（`drive/add-video-fleet-cadence` @ `7de97509`）
之上。至此 `caas-video-loop` 蓝图 v10 共 11 条故事全部 `ready` 并各自挂 change（M1–M11）。