## MODIFIED Requirements

### Requirement: 控制台多周趋势与周次切换

控制台 HTTP 服务 SHALL 提供只读 `GET /api/content/trend?weeks=&anchor=`，返回 `metrics.build_trend(weeks, anchor)`
（含 `series`）；weeks 缺省 4，非整数或越界 MUST 返回 400 `{"error":"invalid_weeks"}`；anchor 非法 MUST 返回
400 `{"error":"invalid_day"}`；POST MUST 返回 405 `{"error":"method_not_allowed"}`。首页 MUST 含「多周指标趋势」
区块、周次切换控件 `#week-anchor` 与「回到本周」，weekly / scorecard / trend 共用 anchor，模板保持零外链。

#### Scenario: 趋势路由与首页区块

- **WHEN** 起控制台（port=0）后 GET `/`、GET `/api/content/trend?weeks=2&anchor=2026-12-16`、
  GET `/api/content/trend?anchor=bad-day`、GET `/api/content/trend?weeks=0|13|abc`、POST `/api/content/trend`
- **THEN** 首页 200 且含「多周指标趋势」「切换周次」「回到本周」「需关注告警」与 `/api/content/trend`；
  接口 200 与模块 `build_trend` 口径一致；非法参数分别 400 `invalid_day` / `invalid_weeks`；
  POST 405 `method_not_allowed`；请求前后各表行数不变

## ADDED Requirements

### Requirement: 控制台趋势可视化

首页「多周指标趋势」MUST 新增平台互动率折线图（Canvas `#trend-chart-rate`，每平台实线互动率 + 同色虚线
基线）、每周需关注告警数柱状图（Canvas `#trend-chart-alerts`）与「平台维度对比」表（`#trend-platform-table`，
列：平台 / 最新周互动率 / 上周 / 环比变化 / 基线 / 最新状态 / 告警周 / 告警数 / 最佳·最差周），数据取自
`series`，空数据显示空态，模板 MUST 零外链。

#### Scenario: 趋势折线图与平台对比表

- **WHEN** 起控制台读 `GET /` 与 `GET /api/content/trend?weeks=2&anchor=2026-12-16`、`weeks=1`
- **THEN** 首页 200 且含「平台互动率折线图」「每周需关注告警数」「平台维度对比」、`trend-chart-rate` /
  `trend-chart-alerts` / `trend-platform-table` / `trend-platform-rows` / `drawRateChart` / `drawAlertsChart` /
  `renderTrendPlatforms` / `getContext("2d")` 且不含 `http://` / `https://`；接口 `series` 与 `build_trend`
  一致（双平台、xiaohongshu latest=0.11 / delta=-0.05 / alerts_total=3），单周 delta 为 `null`；读请求前后各表行数不变
