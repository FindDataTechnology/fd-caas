## ADDED Requirements

### Requirement: 控制台多周趋势与周次切换

控制台 HTTP 服务 SHALL 提供只读 `GET /api/content/trend?weeks=&anchor=`，返回 `metrics.build_trend(weeks, anchor)`；
weeks 缺省 4，非整数或越界 MUST 返回 400 `{"error":"invalid_weeks"}`；anchor 非法 MUST 返回 400
`{"error":"invalid_day"}`；POST MUST 返回 405 `{"error":"method_not_allowed"}`。首页 MUST 含「多周指标趋势」
区块、周次切换控件 `#week-anchor` 与「回到本周」，weekly / scorecard / trend 共用 anchor，模板保持零外链。

#### Scenario: 趋势路由与首页区块

- **WHEN** 起控制台（port=0）后 GET `/`、GET `/api/content/trend?weeks=2&anchor=2026-12-16`、
  GET `/api/content/trend?anchor=bad-day`、GET `/api/content/trend?weeks=0|13|abc`、POST `/api/content/trend`
- **THEN** 首页 200 且含「多周指标趋势」「切换周次」「回到本周」「需关注告警」与 `/api/content/trend`；
  接口 200 与模块 `build_trend` 口径一致；非法参数分别 400 `invalid_day` / `invalid_weeks`；
  POST 405 `method_not_allowed`；请求前后各表行数不变