# Tasks: harden-gc-pin-persistence

## tasks

### T1 pin 落盘加固

- [x] T1.1 `server.mjs`：`persistAssetRefs` 写每实例文件 `.pinned.<instanceId>`（`VAAS_RENDER_INSTANCE_ID` 优先，缺省 pid）；失败时记 `console.error`、累加 `pins.persist_failures`（进 `/healthz`）、写 `.pinned.untrusted` 哨兵。验证：`gc-pin-hardening` 写失败夹具断言哨兵存在且 GC 拒删。
- [x] T1.2 `server.mjs`：启动时写一次 pin，并每 `VAAS_RENDER_PIN_HEARTBEAT_S`（默认 300s）心跳重写。验证：`/healthz` 暴露 `pins.persist_failures`。

### T2 GC fail-safe 与并发

- [x] T2.1 `gc-assets.mjs`：并集读取所有 `.pinned*` 实例文件；哨兵、`.pinned*.tmp`、mtime 超 3 心跳任一命中即 `ok:false` 不删。验证：陈旧 pin 夹具拒删。
- [x] T2.2 `gc-assets.mjs`：`unlink` 前重读并集 pin，命中新 pin 跳过。验证：`beforeUnlink` 注入 pin 后资产保留。
- [x] T2.3 `gc-assets.mjs`：逐项 `statSync` 包 try 跳过、`readdir` 失败不删。验证：悬空链接夹具不中断扫描。

### T3 临时残留与 TTL 口径

- [x] T3.1 `gc-assets.mjs` 与 `server.mjs` 回收超龄 `<sha>.<pid>.<hex>.{tmp,part}`，TTL 取 `VAAS_RENDER_TMP_TTL_H`（默认 24h）。验证：超龄 tmp/part 删除、新鲜保留。
- [x] T3.2 统一 TTL 解析：`TTL=0` 两侧都按 1h 下限。验证：90 分钟龄资产在 `TTL=0` 下被删。

### T4 自证与接线

- [x] T4.1 新增 `render-plane/test/gc-pin-hardening.mjs`，接入 `render-plane/package.json` 与 `.github/workflows/ci.yml`；更新 `gc-reference-aware.mjs` 适配每实例 pin 文件。
- [x] T4.2 RED 对照：旧 GC 在 `TTL=0` 夹具 `removed:0`、陈旧 pin 夹具 `removed:1`；旧 server 双实例 `.pinned` 只剩后者。证据记入 design.md。

### T6 独立复核 v2 修正

- [x] T6.1 哨兵按实例 `.untrusted.<id>`；成功写只清自己的哨兵，失败不删旧 pin 文件。验证：F2 夹具（A 失败、B 成功）哨兵仍在、A 旧 pin 保留。
- [x] T6.2 GC 自愈陈旧 `.pinned*.tmp`（超 3×心跳回收）与陈旧哨兵。验证：F7 夹具恢复删除。
- [x] T6.3 GC 并集前剔除陈旧 per-instance pin 文件，死实例不再永久保护。验证：F1 夹具资产被回收。
- [x] T6.4 `pins.persist_failures` 成功写后复位。

### T7 独立复核 v3 修正

- [x] T7.1 全部 pin 文件明确陈旧且无活实例时允许继续回收；真夹具（无 `.pinned.live`）资产可删。验证 6c。
- [x] T7.2 导出 `pinPersistFailureCount()`，夹具断言失败累加、成功后复位并清哨兵。验证 2c。
- [x] T7.3 pin 文件写 `#hb_ms`，GC 按声明心跳判陈旧；夹具覆盖 server/GC env 不一致。验证 6d。
- [x] T7.4 实例 ID 默认 `hostname-pid`、`VAAS_RENDER_INSTANCE_ID` 覆盖，README 记录。

### T5 验收

- [x] T5.1 `node render-plane/test/gc-reference-aware.mjs && node render-plane/test/gc-pin-hardening.mjs && node render-plane/test/asset-quota.mjs && node render-plane/test/asset-queue-pin.mjs` 全绿。
- [x] T5.2 `openspec validate harden-gc-pin-persistence --strict` 通过；归档。
