# Tasks

## 1. 组件/积木库

- [ ] 1.1 封装 composition 组件（转场/动效字/图表/榜单卡/地图/3D/运镜）为可复用模块，取 `theme.ts` 令牌、`seek(t)` 纯函数、零外链。验证：组件渲染帧级确定；不引外部依赖。
- [ ] 1.2 组件单测：同参数两次产出同构片段；主题令牌不硬编码。验证：单测红绿对照。

## 2. 类型化场景 spec → composition

- [ ] 2.1 定义 scene spec JSON schema（画幅/时间轴/scenes[组件+数据+时长]）。验证：schema 校验用例（缺字段在编译前报错）。
- [ ] 2.2 实现 spec→composition 构造器（复用 `_scene_guard` 零外链 + 结构校验 + 同输入同 slug）。验证：同 spec 双跑字节一致；负例编译前报错（TTS 前）。

## 3. 数据绑定

- [ ] 3.1 图表/榜单组件接入数据序列→动画映射（柱生长/折线描画/排名弹出），取快照只读。验证：给定快照渲出对应动画、数值一致；空/读失败明确报错。
- [ ] 3.2 （可选）接 fd-daas 只读序列，README 标 as_of。验证：真实序列端到端出片。

## 4. AI 写代码入口

- [ ] 4.1 LLM 从意图/剧本产出 spec/HTML，走既有渲染 + 相同结构校验 + `_scene_guard`。验证：出图车道 down 时仍能出片；AI 产物过双跑确定性与零外链门。
- [ ] 4.2 按 user 归属计量（复用既有多租户口径）。验证：产物 owner=调用用户。

## 5. 类型固化（升 stable）

- [ ] 5.1 carousel / listicle / data-viz / kinetic-quote / news-flash 各补 `example/`+`README.md`，端到端渲出 mp4 + preflight。验证：example 输入 e2e 绿、双跑一致。
- [ ] 5.2 结构负例 e2e（段数/条目数不符渲染前报错）。验证：负例必红。
- [ ] 5.3 实发一次后把 type.json `status` 升 `stable`。验证：升后回归绿。

## 6. 预览与迭代

- [ ] 6.1 单帧预览：对 composition 在目标 t 渲染一帧（不产整片、不计整片成本）。验证：预览帧与整片同引擎/同 composition。
- [ ] 6.2 失败可重渲、不产部分产物；计划键稳定（BGM/主题变→换 slug）。验证：计划稳定性测试。

## 7. 验收

- [ ] 7.1 端到端：一段真实数据 + 一个 spec → 确定性 mp4，双跑字节一致，owner=用户。
- [ ] 7.2 负例：AI 产物含外链/随机源 → 被零外链/确定性门拒绝。
- [ ] 7.3 本地 stdio 与托管实例同 type+script+inputs 产物同构。
