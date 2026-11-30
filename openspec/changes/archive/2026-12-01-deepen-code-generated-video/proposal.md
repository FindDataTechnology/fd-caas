# Proposal

## Why

"代码生成视频"（程序化/模板/数据驱动 → 确定性命中帧渲染）是 VAAS 渲染面最该做厚的一档：确定性、可复现、本地零上游成本、不依赖图像生成车道。地基已具备——渲染面是 HTML composition → mp4 的无状态引擎，`video-types` 已给 `html_full` 逃生口（调用方提供完整 HTML，逐帧重放，同输入同字节流；且明确"不为每种数据源新增类型，映射归调用方"）。

但这条正门现在很薄：
- **写"好看"门槛高**：没有可复用的 composition 组件/积木库，调用方得手写整段 HTML；HyperFrames 的转场/动态字/图表/地图/3D/运镜没被封装。
- **数据驱动只有 `data-viz` 一个 preset**，且未绑定真实数据源。
- **"谁写这段代码"没闭环**：AI 完全可以从意图/剧本产出确定性 composition（比 AI 出图便宜、可复现），但没有这条路。
- **7 模板里 5 个仍 `experimental`**，缺 example/e2e/README 固化。
- **只有成片**，没有单帧预览 / 计划稳定 / 重渲校准。

本变更把 `html_full` 从"裸 HTML 逃生口"升级为「组件库 + 数据绑定 + AI 写代码 + 预览迭代」的可编程成片系统——**聚焦 code→video，明确不碰 AI 出图 / 文生视频**。

## What Changes

- **组件/积木层 + 类型化 spec**：把 HyperFrames 高质量 blocks（转场/动效字/图表/地图/3D/运镜）封装为可复用 composition 组件；提供一层「类型化场景 spec（JSON）→ composition」的构建入口，让"写视频"像搭积木，确定性不变（仍走 seek(t) 纯函数 + 同输入同字节）。
- **数据绑定**：`数据 → 视频`——把真实数据序列（fd-daas / 表）绑到图表/榜单/速报组件的动画映射，多源经同一 spec 表达，MUST NOT 为每个数据源新增视频类型。
- **AI 写代码（非写像素）**：LLM 从剧本/意图产出 composition spec/HTML（确定性、可复现、按用户计量），走既有 `html_full`/spec 渲染；剧创"脚本→结构化场景→成片"整条不依赖图像生成车道。
- **类型固化**：5 个 experimental 类型补 example/README/e2e 端到端渲出 mp4，实发一次后升 `stable`。
- **预览与迭代**：单帧预览、编译计划稳定（同输入同 slug/同产物）、失败可重渲校准。

## Capabilities

### New Capabilities

- `code-video-composition`: 可编程成片系统——组件/积木库 + 类型化场景 spec→composition 构建入口 + 数据绑定 + AI 写代码入口 + 单帧预览。复用现有确定性渲染面与 html_full 契约，不新增引擎。

### Modified Capabilities

- `video-types`: 5 个 experimental 类型补 example/README/e2e 升 `stable`；组件化与数据绑定纳入类型实现口径（映射归调用方，仍不新增每数据源类型）。

## Impact

- `fd-caas/render-plane`：无契约变更（仍 HTML→mp4）；如需组件库随包/示例，仅加静态资源。
- `fd-caas/mcp-server/mcp_server`：`tools/storyboard_composition.py`、`typed_scenes/`、`composition.py` 增加组件/spec 构建入口；`tool-surface.json` 视需要暴露 `compose`-类入口（或复用 `render_video` type/html_full）。
- 数据绑定：可选接 `fd-daas` / 数据源（只读），把序列喂到图表 anim 映射。
- 剧创（`fd-juchuang`，跨仓、另行）：作为 AI-写代码的消费者（脚本→spec→render）。
- 不引入新上游生成依赖；不碰图像/文生视频车道。

## Non-Goals

- 不改渲染面 HTML→mp4 引擎与隔离/确定性契约。
- 不做 AI 出图 / 图生视频 / 文生视频（本变更聚焦代码生成视频）。
- 不为每个数据源新增一个视频类型（遵既有约束，统一走 spec/html_full）。
- 不做真实资金结算（渲染本地 0 成本；TTS 段计费沿用现口径）。
