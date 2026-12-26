---
lane: deep
stories: [us-cvl-metrics-scorecard]
---

# Proposal: add-video-metrics-scorecard

## Why

M11 已有四层 24 项指标字典（`metric_dictionary`）与自然周复盘（`metrics_weekly_review`），
但控制台「本周复盘」只渲染了产出九槽与平台互动率中位数：质量层（证据完整率 / 审片通过率 /
快照成功率）、闭环层（快照覆盖率 / 有效复盘结论）以及 `evaluations` 的阈值判定都没有出现在页面上。
人只能分别对照字典和周复盘 JSON 才知道哪一层健康、哪项跌出基线带；智能体也没有一个工具能一次拿到
「24 项指标的当前值 + 状态 + 需关注告警」。持续迭代缺少一屏可见、可执行的体检结论。

本 change 新增 `metrics.build_scorecard(anchor)` 四层指标体检读面、本地工具 `metrics_scorecard`，
并在控制台新增 `GET /api/content/scorecard` 与首页「指标体系体检」区块（四层指标卡片、状态计数、
需要关注列表）。

## What Changes

- `content_loop/metrics.py`：新增 `build_scorecard(anchor=None, now=None)`（只读、确定性）：
  - 产出层 9 槽：周窗口合计值（有值 → `no_policy`「仅记录」，无值 → `no_value`）
  - 质量层 3 项 + 闭环层 2 项：复用 `weekly_review` 的取值与 `evaluate_metric` 判定（`healthy` / `alert` / `no_policy` / `no_value` / `no_baseline`）
  - 效果层 10 项：按平台取本周 `(item, platform)` 最新 ok 快照的中位数，按 28 天回看基线带判定；
    总体状态按告警优先聚合（任一平台 `alert` → 总体 `alert`）
  - `evaluations`：每平台 × 10 效果指标 + 5 个周评估（顺序稳定）
  - `attention`：所有 `state=="alert"` 的评估项，带指标名/层/范围/显示值/基线带
  - `counts`：`total / by_layer / by_state / alerts`
- 工具面：新增本地 stdio 工具 `metrics_scorecard(anchor=None)`（非法 anchor 返回
  `{ok:false, error:"invalid_day"}`）；`tool-surface.json` 登记；stdio 59 → 60，content-loop 29 → 30，
  hosted 保持 23。
- 控制台：新增只读 `GET /api/content/scorecard?anchor=`（POST 405、非法 anchor 400）；首页新增
  「指标体系体检」区块：状态计数 chips、需要关注告警 chips、四层指标卡片（名称/归属/口径/当前值/状态，
  效果层附各平台值与状态），随 `loadAll()` 刷新，保持零外链。
- 单测、故事探针 `story_probe_metrics_scorecard.py`（3 场景）、蓝图 v17 新增 `us-cvl-metrics-scorecard`。

## Non-Goals

- 不新增/修改指标定义、阈值策略或 `weekly_review` 返回字段口径。
- 不新增数据库表/列，不写任何表（纯只读投影）。
- 不新增控制台写动作、不改变审片/回复/采集路由与令牌门。
- 不实现历史趋势折线图：本期只做当前周体检快照；趋势留给后续 change。
