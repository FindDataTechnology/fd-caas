# Design

## Context

- 渲染面（`render-plane/server.mjs`）：无状态 `POST /v1/render`，composition(HTML+assets) → mp4，确定性、按作业隔离。
- 组合层（`mcp-server/mcp_server/tools/`）：`typed_scenes`（`## 段名` 分段 → TTS/voise_path 对齐 → 段 clips + 字幕轨 + BGM 轨 → `build_typed_composition` 出 HTML）；`composition.py`/`storyboard_composition.py`；`BUILDER_REGISTRY`（契约 v2：`build_composition(segments, inputs, size, theme)` + `validate_inputs`）；`render.py` 调度、`_scene_guard` 零外链、billing（tts_segments/owner）。
- 既有 `html_full`：调用方给完整 HTML → 逐帧重放、同输入同字节。类型映射归调用方（不新增每数据源类型）。
- 7 类型 type.json：5 experimental（hyperframes）+ 2 stable（screen-recording/voiceover）。

## Goals / Non-Goals

**Goals**：组件/积木库；spec→composition 构建入口；数据绑定；AI 写代码入口（复用 html_full/spec，不碰出图）；类型固化 + 预览。
**Non-Goals**：改渲染引擎/契约；AI 出图/文生视频；每数据源新类型；资金结算。

## Decisions

### D1 组件库 = 在组合层封装 HyperFrames 能力，不动渲染面
把转场/动效字/图表/榜单/地图/3D/运镜等封装为 TS/HTML 片段组件（取 `theme.ts` 令牌、`seek(t)` 纯函数），产出仍是标准 composition HTML。渲染面零改动。备选：引入外部组件框架——否决，破坏"零外链/确定性"。

### D2 spec→composition 构建入口（JSON schema）
定义类型化 scene spec（画幅/时间轴/scenes[组件+数据+时长]），构造器编译为 composition HTML。复用 `_scene_guard`（零外链）与结构校验；编译前（TTS 之前）报错。与 `build_typed_composition` 并存：spec 是更高层、更通用的一层。备选：直接暴露低层 composition JSON——否决，门槛高、易错。

### D3 数据绑定走"快照只读"
`data-viz` 等组件接真实序列时，取数据快照（id/时间范围固定）注入动画映射；渲染期不读实时源（保确定性）。数据缺失明确报错。接 fd-daas 用只读查询。

### D4 AI 写代码 = 复用 html_full/spec + 同守卫
LLM 产 spec 或 HTML，走既有渲染；复用相同结构校验 + `_scene_guard` 零外链 + 确定性双跑门禁；按 user 归属计量。不新增绕过路径。备选：AI 直接产像素——否决（正是本变更排除的出图/文生视频）。

### D5 预览 = 单帧
整片前取代表性帧：对 composition 在目标 t 渲染一帧（可经 render 面单帧/或 `render_still` 对 composition HTML 截图）。不产整片、不计整片成本。

### D6 类型固化门
每类型 example 输入端到端 mp4 + preflight + 双跑一致 + 结构负例 → 升 stable；写入 e2e。

## Risks / Trade-offs

- 组件库若引入外部依赖会破"零外链/确定性"——组件 MUST 内置（echarts 已 vendor 模式）。
- spec 层与 builder 层并存可能重复——以 spec 为上层、builder 为下层基元，避免两套语义。
- 数据快照过期导致"数据驱动"是某时点——README 明示 as_of，不宣称实时。
- 单帧预览若不稳会误导——预览 MUST 与整片同一 composition/引擎版本。

## Migration / Rollout

- 先组件库 + spec 入口（不改现有类型行为）；再把 5 类型逐个迁到组件库实现并固化升 stable；数据绑定与 AI 入口随后；预览最后。灰度：spec/html_full 与既有 type 模式并存。
