# Spec Delta

## ADDED Requirements

### Requirement: 视频类型必须有 example/README/e2e 并固化升 stable

每个视频类型（carousel / listicle / data-viz / kinetic-quote / news-flash）SHALL 随附 `README.md` 与 `example/` 示例输入；用 example 输入 MUST 能端到端渲出 mp4 且 preflight 通过；初始 `status=experimental`，实际成功出片一次后 SHALL 升 `stable`。e2e MUST 断言确定性（同输入同产物）与结构校验（段数/条目数不匹配在渲染前报错）。

#### Scenario: example 端到端
- **WHEN** 用某类型的 example 输入触发渲染
- **THEN** 产出 mp4 且 preflight 通过，双跑字节一致

#### Scenario: 结构不符早报错
- **WHEN** listicle 条目数与口播段数不符
- **THEN** 渲染前报错并列出段数/条目数对照

### Requirement: 类型实现纳入组件与数据绑定口径

各类型 SHALL 以可复用 composition 组件实现（复用 code-video-composition 的组件库），动效由 `seek(t)` 纯函数驱动、配色字体取品牌令牌；`data-viz` 等 SHALL 支持把真实数据序列绑定到图表动画。类型 MAY 引用 spec 构建入口，但 MUST NOT 为单一类型改动核心渲染调度，MUST NOT 依赖 node/Remotion 运行时（echarts 已 vendor、CJK 栈内置）。

#### Scenario: 本地与托管同构
- **WHEN** 同一 type+script+inputs 在本地 stdio 与托管实例渲染
- **THEN** 产物同构（确定性、零外链）
