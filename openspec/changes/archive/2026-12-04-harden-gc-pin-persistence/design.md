# Design: harden-gc-pin-persistence

## 约束

pin 清单是 server 内存引用表的跨进程投影，GC 是独立进程。失败方向必须永远是「多占盘」而不是「误删活动资产」。任何写失败、清单陈旧、读取不完整都必须让 GC 拒删。

## 方案

1. **每实例 pin 文件**：`persistAssetRefs` 只写 `<assets>/.pinned.<instanceId>`（`VAAS_RENDER_INSTANCE_ID` 缺省取 pid），内容是本实例内存引用表。`releaseAssetRef` 只改自己的文件，不再整表覆写别人。GC 用 `/^\.pinned(\.|$)/` 收集所有实例文件读并集（兼容旧 `.pinned`）。
2. **写失败可观测 + fail-safe**：
   - 失败时 `console.error`，计数器 `pinPersistFailures` 进 `/healthz` 的 `pins.persist_failures`。
   - 尽力写 `.pinned.untrusted` 哨兵；GC 见哨兵即拒绝删除。
   - server 启动时与每 `VAAS_RENDER_PIN_HEARTBEAT_S`（默认 300s）重写一次 pin；GC 计算 pin 文件最新 mtime，超过 3 个心跳即判「陈旧」，拒绝删除。这样即使哨兵本身因盘满写不进，持续失败也会在 <=3 心跳内把清单判为不可信。
   - 任一并集内存在 `.pinned*.tmp`（某实例正在写或写失败遗留）也判不可信。
3. **TOCTOU**：GC 选定候选后、`unlink` 前重读并集 pin；期间新到的 pin 命中则保留该候选。为可测，`runGc({ beforeUnlink })` 暴露一个回调缝，CLI 不传。
4. **逐项容错**：`statSync` 包 try，抛错（并发删除/悬空链接）计 `skipped` 并继续；`readdir` 失败返回 `ok:false` 不删。
5. **临时残留**：回收匹配 `<sha>.<pid>.<hex>.{tmp,part}` 且超过 `VAAS_RENDER_TMP_TTL_H`（默认 24h）的文件；它们不受 pin 保护。server 启动 sweep 也做同样回收。
6. **TTL 口径统一**：GC 与 server 都先 `Number.parseInt` 再 `Number.isFinite` 判断缺省，然后 `Math.max(1, …)`；`VAAS_RENDER_ASSET_TTL_H=0` 两侧都按 1h。

## 取舍

- 选每实例文件而非 merge-on-write：merge 需要 owner 归属才能在 release 时移除自己的引用，且崩溃实例的引用无法清；分文件天然隔离，GC 读并集更简单。
- 心跳而非只靠哨兵：盘满/目录不可写时哨兵也可能写不进，mtime 陈旧检测是最后一道 fail-safe。代价是长时间无活动的实例仍会每 5 分钟写一次小文件。
- `runGc` 导出 + `beforeUnlink` 缝：让 TOCTOU 可确定性测试，CLI 行为不变。
- 已知限制（shortcut）：目录完全不可写时，从「写失败」到「mtime 判陈旧」之间有最多 3 个心跳（默认 15 分钟）窗口；彻底消除需让 `markAssetRef` 失败即拒绝作业，超出本轮范围。in-process `sweepAssets`/`evictAssets` 仍只看本实例内存引用，跨实例仅外部 GC 读并集。

## 验证

- `render-plane/test/gc-pin-hardening.mjs`：多实例并集保留、写失败哨兵拒删、陈旧 pin 拒删、TOCTOU 救回、stat 抛错跳过、tmp/part 回收、TTL=0 口径。
- RED（改动前）：旧 GC 对 `TTL=0` + 90 分钟龄资产 `removed:0`（按 168h 保留）；旧 GC 对 2h 未更新的 pin `removed:1`（删掉活动资产）；旧 server 两实例各 pin 一个资产后 `.pinned` 只剩后者，前者会被旧 GC 删除。
- GREEN（改动后）：同一夹具新 GC 分别 `removed:1`、`ok:false`、两个 pin 文件并集保留两者。
