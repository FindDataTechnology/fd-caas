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

## v2 复核修正（独立复核 REJECT 项）

1. **哨兵按实例**：写失败只留 `.untrusted.<instanceId>`，成功写只清自己的哨兵；不再全局 `unlink` 别人的失败标记，也不再在失败时删掉本实例旧 pin 文件（保留既有 pin，靠哨兵 + 陈旧检测 fail-safe）。
2. **写临时文件自愈**：GC 对 `.pinned*.tmp` 不再一律永久判不可信；超过 3×心跳的视为崩溃残留回收，新鲜的本轮拒删。
3. **死实例 pin 剔除**：并集读取前剔除超过 3×心跳未更新的 per-instance pin 文件（含陈旧哨兵），避免 `pid` 复用/崩溃后永久保护资产。
4. **失败计数复位**：`pins.persist_failures` 在本实例写成功后清零，不再 latch 历史失败。
5. TOCTOU（106→108 的无跨进程锁窗口）记录为已知限制，不阻塞。

## v3 复核修正

1. **只死实例 pin 时允许删**：全部 pin 文件都明确过期（有过期文件被剔除、无 live 文件）时返回 trusted（空并集）继续回收，不再因 `live=0` 永久 fail-safe；完全没有任何 pin 文件仍拒删。陈旧文件在扫描结束后统一清理，避免 unlink 前复检因文件消失误判。
2. **persist_failures 复位测试**：导出 `pinPersistFailureCount()`，新增子进程夹具「失败→移除阻塞→成功」断言计数 1→0 且哨兵清除。
3. **心跳 env 一致性**：pin 文件首行写 `#hb_ms=<server 心跳>`，GC 按文件声明的心跳判陈旧（`max(GC env, 声明)×3`），server/GC env 不一致时不会把活实例 pin 判死；补夹具（GC env 300s、server 声明 1h、pin 30 分钟龄 → 保留）。
4. **实例 ID 唯一性**：默认 `${HOSTNAME || hostname}-${pid}`（k8s HOSTNAME 即 pod 名），避免容器内 pid=1 多副本撞名；`VAAS_RENDER_INSTANCE_ID` 可显式覆盖，README 记录。

## 取舍

- 选每实例文件而非 merge-on-write：merge 需要 owner 归属才能在 release 时移除自己的引用，且崩溃实例的引用无法清；分文件天然隔离，GC 读并集更简单。
- 心跳而非只靠哨兵：盘满/目录不可写时哨兵也可能写不进，mtime 陈旧检测是最后一道 fail-safe。代价是长时间无活动的实例仍会每 5 分钟写一次小文件。
- `runGc` 导出 + `beforeUnlink` 缝：让 TOCTOU 可确定性测试，CLI 行为不变。
- 已知限制（shortcut）：目录完全不可写时，从「写失败」到「mtime 判陈旧」之间有最多 3 个心跳（默认 15 分钟）窗口；彻底消除需让 `markAssetRef` 失败即拒绝作业，超出本轮范围。in-process `sweepAssets`/`evictAssets` 仍只看本实例内存引用，跨实例仅外部 GC 读并集。GC 与 server 之间无跨进程锁，`beforeUnlink` 复检后到 `unlink` 之间仍有 106→108 的极小窗口。

## 验证

- `render-plane/test/gc-pin-hardening.mjs`：多实例并集保留、写失败哨兵拒删、**A 失败后 B 成功不清 A 哨兵且 A 旧 pin 保留**、**陈旧 `.pinned*.tmp`/哨兵/死实例 pin 自愈**、TOCTOU 救回、stat 抛错跳过、tmp/part 回收、TTL=0 口径。
- RED（改动前）：旧 GC 对 `TTL=0` + 90 分钟龄资产 `removed:0`（按 168h 保留）；旧 GC 对 2h 未更新的 pin `removed:1`（删掉活动资产）；旧 server 两实例各 pin 一个资产后 `.pinned` 只剩后者，前者会被旧 GC 删除；旧 v1 修复后 F2 `removed:1`（B 清 A 哨兵）、F7 永久 `no-trustworthy-pin-state`、F1 死实例永久保护。
- GREEN（改动后）：同一夹具新 GC 分别 `removed:1`、陈旧文件被回收后恢复、两个 pin 文件并集保留两者、F2/F7/F1 全部转绿；v3 追加「只死实例 pin 可删」「失败后复位」「心跳声明优先」夹具全绿。
