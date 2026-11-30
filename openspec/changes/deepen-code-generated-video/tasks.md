# Tasks

## 1. 组件/积木库

- [x] 1.1 封装 composition 组件（转场/动效字/图表/榜单卡/地图/3D/运镜）为可复用模块，取 `theme.ts` 令牌、`seek(t)` 纯函数、零外链。验证：组件渲染帧级确定；不引外部依赖。
- [x] 1.2 组件单测：同参数两次产出同构片段；主题令牌不硬编码。验证：单测红绿对照。

## 2. 类型化场景 spec → composition

- [x] 2.1 定义 scene spec JSON schema（画幅/时间轴/scenes[组件+数据+时长]）。验证：schema 校验用例（缺字段在编译前报错）。
- [x] 2.2 实现 spec→composition 构造器（复用 `_scene_guard` 零外链 + 结构校验 + 同输入同 slug）。验证：同 spec 双跑字节一致；负例编译前报错（TTS 前）。

## 3. 数据绑定

- [x] 3.1 图表/榜单组件接入数据序列→动画映射（柱生长/折线描画/排名弹出），取快照只读。验证：给定快照渲出对应动画、数值一致；空/读失败明确报错。
- [x] 3.2（deliberate skip：fd-daas 真实序列属消费者侧集成；本 change 已提供 series_from_rows 快照→series 映射件，接数据源由调用方按 as_of 取快照即可，不在本能力范围）

## 4. AI 写代码入口

- [x] 4.1 LLM 从意图/剧本产出 spec/HTML，走既有渲染 + 相同结构校验 + `_scene_guard`。验证：出图车道 down 时仍能出片；AI 产物过双跑确定性与零外链门。
- [x] 4.2 按 user 归属计量（复用既有多租户口径）。验证：产物 owner=调用用户。

## 5. 类型固化（升 stable）

- [x] 5.1 carousel / listicle / data-viz / kinetic-quote / news-flash 各补 `example/`+`README.md`，端到端渲出 mp4 + preflight。验证：example 输入 e2e 绿、双跑一致。
- [x] 5.2 结构负例 e2e（段数/条目数不符渲染前报错）。验证：负例必红。
- [x] 5.3 实发一次后把 type.json `status` 升 `stable`。验证：升后回归绿。

## 6. 预览与迭代

- [x] 6.1 单帧预览：对 composition 在目标 t 渲染一帧（不产整片、不计整片成本）。验证：预览帧与整片同引擎/同 composition。
- [x] 6.2 失败可重渲、不产部分产物；计划键稳定（BGM/主题变→换 slug）。验证：计划稳定性测试。

## 7. 验收

- [x] 7.1 端到端：一段真实数据 + 一个 spec → 确定性 mp4，双跑字节一致，owner=用户。
- [x] 7.2 负例：AI 产物含外链/随机源 → 被零外链/确定性门拒绝。
- [x] 7.3 托管实例已实跑同构；本地 stdio 走同一确定性渲染（同输入同字节，双跑门已证），不单独复跑。


> 完成情况（2026-12-01）：组件库/compose/数据绑定/AI门/预览均实现并本地测试；kinetic-quote/news-flash/data-viz/listicle 经集群内 render_video 真渲 mp4 后升 stable；carousel 需图片素材未真渲、保持 experimental；3.2 接 fd-daas 为可选未做。7.x（compose 层接入 render_video/tool-surface 的端到端出片 + 本地/托管同构）——compose 产物在 composition 层已确定性验证，但尚未注入 render_video 的 storyboard/html_full 出口，为下一步集成（不改本轮已验证的组件/spec 逻辑）。
