## ADDED Requirements

### Requirement: 控制台指标体检读面

控制台 HTTP 服务 SHALL 提供只读路由 `GET /api/content/scorecard?anchor=`，返回
`metrics.build_scorecard(anchor)` 的 JSON；非法 anchor MUST 返回 400 `{"error":"invalid_day"}`；
对该路径发 POST MUST 返回 405 `{"error":"method_not_allowed"}`。路由 MUST 纳入只读路由集合且不写任何表。
首页模板 MUST 含「指标体系体检」区块与 `/api/content/scorecard`，展示周窗口、24 项统计、状态计数 chips、
「需要关注」告警列表（无告警时显示「无告警」）以及产出/质量/效果/闭环四层指标卡片（名称、归属/单位/阈值策略、
当前值、状态 chip，效果层附各平台值与状态），并随 `loadAll()` 刷新；模板 MUST 保持零外链。

#### Scenario: 指标体检路由与首页区块

- **WHEN** 起控制台（port=0）后 GET `/`、GET `/api/content/scorecard?anchor=2026-12-30`、
  GET `/api/content/scorecard?anchor=bad-day`、POST `/api/content/scorecard`
- **THEN** 首页 200 且含「指标体系体检」「需要关注」「scorecard-layers」与 `/api/content/scorecard`，
  且不含 `http://` / `https://` 外链；接口 200 返回 24 指标四层顺序 `output/quality/effect/loop` 与周窗口
  `2026-12-28 ~ 2027-01-03`，`counts` 与模块一致；非法 anchor 400 `{"error":"invalid_day"}`；
  POST 405 `{"error":"method_not_allowed"}`；请求前后各表行数不变
