# Proposal: harden-gc-pin-persistence

## Why

上一轮 `fix-gc-reference-aware` 把资产 GC 改成引用感知，但独立复核登记了五个高危缺口，均会让 GC 误删仍被作业引用的资产：

1. `server.mjs` 的 `persistAssetRefs` 吞掉写失败（空 catch）。盘满/目录不可写时旧 `.pinned` 仍在，GC 把它当权威清单，删掉未落进清单的新活动资产。
2. pin 清单是**整表覆写、后写者胜**。多实例运行时，实例 B 的一次写会把实例 A 的引用擦掉，GC 只看到最后一个实例的引用。
3. GC 在扫描开始时读一次 pin，到 `unlink` 之间没有复检（TOCTOU）：候选确定后新入队的作业 pin 救不回资产。
4. `gc-assets.mjs` 的 `statSync` 未包 try：并发删除让某候选 stat 抛错会中断整轮扫描，剩余资产不再处理。
5. `.tmp`/`.part` 中断上传残留永远不被回收（正则只认 64-hex）；`TTL=0` 时 GC 解析成 168h、server 解析成 1h，两侧口径不一致。

## What Changes

- pin 落盘改为**每实例一份** `<assets>/.pinned.<instanceId>`，实例 ID 取 `VAAS_RENDER_INSTANCE_ID` 或 pid；GC 读所有实例文件的并集。
- `persistAssetRefs` 失败时：`console.error` + `/healthz` 暴露 `pins.persist_failures` 计数（成功写后复位）；写**本实例** `.untrusted.<instanceId>` 哨兵让 GC 拒删，成功写只清自己的哨兵，失败不删旧 pin 文件；server 另按心跳周期重写 pin，GC 回收超过 3×心跳的陈旧 pin/哨兵/写临时文件（死实例自愈）。
- GC 在每次 `unlink` 前重读 pin；读到新 pin 则跳过该候选。
- GC 逐项 `statSync` 包 try，失败跳过继续；`readdir` 失败输出 `ok:false` 不删。
- 回收超龄 `.tmp`/`.part`（宽松 TTL，默认 24h，`VAAS_RENDER_TMP_TTL_H`）；server 与 GC 用同一解析口径，`TTL=0` 两侧都取 1h 下限。

## Impact

- `render-plane/server.mjs`、`render-plane/deploy/gc-assets.mjs`
- 新增 `render-plane/test/gc-pin-hardening.mjs`，接入 `render-plane/package.json` 与 `.github/workflows/ci.yml`
- 更新 `render-plane/test/gc-reference-aware.mjs` 以适配每实例 pin 文件

## Non-Goals

- 不改 in-process `sweepAssets`/`evictAssets` 对**其它实例**引用的可见性（本轮只收口外部 GC 与 pin 落盘；in-process 淘汰跨实例仍只保护本实例引用，记为风险）。
- 不改 TTL/配额默认值或引擎契约。
