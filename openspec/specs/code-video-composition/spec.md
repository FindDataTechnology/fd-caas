# code-video-composition Specification

## Purpose
把 VAAS 的 `html_full` 逃生口升级为可编程成片系统：可复用 composition 组件 + 类型化场景 spec + 数据绑定 + AI 写代码入口 + 单帧预览，全部复用既有确定性渲染面（HTML→mp4），不新增引擎、不碰 AI 出图/文生视频。

## Requirements

### Requirement: 可复用 composition 组件库

系统 SHALL 提供一套可复用的 composition 组件（基于 HyperFrames 能力封装：转场、动效文字、图表、榜单卡、地图、3D/运镜等），供 `html_full` 与类型 builder 复用。组件 MUST 由 `seek(t)` 纯函数驱动、无随机源、取品牌主题令牌——同输入 MUST 产出同字节流。组件库 MUST NOT 改变渲染面 HTTP 契约。

#### Scenario: 同输入同产物
- **WHEN** 用同一组组件与参数编译同一 composition 两次
- **THEN** 帧级/字节级结果一致（确定性）

#### Scenario: 取主题令牌
- **WHEN** 组件渲染配色/字体
- **THEN** 取自品牌主题令牌，不硬编码

### Requirement: 类型化场景 spec → composition

系统 SHALL 提供「类型化场景 spec（JSON）→ composition」的构建入口：spec 声明画幅、时间轴、场景与各场景使用的组件/数据，构建器把它编译为 composition HTML 交渲染面。spec→画面的业务映射归调用方；系统 MUST NOT 为每种结构化数据源新增一个视频类型。构建 MUST 确定性、可复算（同 spec 同 slug 同产物），编译期 MUST 做结构校验并在花费（如 TTS）之前报错。

#### Scenario: spec 可复算
- **WHEN** 同一 spec 提交两次
- **THEN** slug 与产物字节一致

#### Scenario: 编译前校验
- **WHEN** spec 缺必填场景字段
- **THEN** 在发起任何 TTS/渲染花费前报错并指明字段

### Requirement: 数据绑定到视觉组件

系统 SHALL 允许把真实数据序列绑定到图表/榜单/速报等组件的动画映射（如柱状生长、折线描画、排名弹出），使"数据→视频"经同一 spec 表达。数据源读取 MUST 只读、确定性（取快照，不在渲染期读实时变动源）；数据缺失 MUST 明确报出而非静默空白。

#### Scenario: 数据驱动图表
- **WHEN** spec 绑定一组真实序列到 bar 组件
- **THEN** 渲染出按该序列的柱状生长动画，数值与快照一致

#### Scenario: 数据缺失
- **WHEN** 绑定的序列为空或读取失败
- **THEN** 明确报错/占位并说明，不静默出空图

### Requirement: AI 写代码而非写像素

系统 SHALL 支持由 AI（LLM）从意图/剧本产出 composition spec 或 HTML，走确定性渲染出片。该路径 MUST NOT 依赖图像生成/文生视频车道；产物 MUST 可复现（同一 spec 同产物）、按用户计量归属。AI 生成物 MUST 经与手写 spec 相同的结构校验与零外链校验。

#### Scenario: 剧本→成片不依赖出图
- **WHEN** 出图车道 down 而走 AI-authored spec 渲染
- **THEN** 仍能渲出确定性成片（不因图像车道不可用而失败）

### Requirement: 单帧预览与计划稳定

系统 SHALL 提供单帧预览（在整片渲染前取代表性帧）与稳定的编译计划（同输入同 slug、计划键稳定并可折入 BGM/主题变化换 slug）；失败 MUST 可重渲而不产生部分产物。

#### Scenario: 先预览后出片
- **WHEN** 用户在整片渲染前请求预览
- **THEN** 返回代表性帧，不产出整片、不计整片成本
