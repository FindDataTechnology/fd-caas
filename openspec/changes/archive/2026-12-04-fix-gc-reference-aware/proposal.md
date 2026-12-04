# Proposal: fix-gc-reference-aware

## Why

渲染宿主的 `render-plane/deploy/gc.sh` 按**文件年龄**盲删资产：`find "$ASSET_DIR" -mmin +TTL -delete`，看不到 server 进程内的引用表（含入队 pin）。一个 8 天前上传、今天仍被作业引用的资产会被删；`placeAssets` 的硬链只能救已经落进 job 目录的多数情况。验证方已把该缺陷登记为接受风险，现收口。

## What Changes

- server 把活动引用（mark/release，含排队 pin）落到 `<assets>/.pinned`，作为跨进程可读的 pin 清单。
- 新增 `render-plane/deploy/gc-assets.mjs`：删超龄且**不在 pin 清单**的资产；读不到 pin 清单时不删（保守）。
- `gc.sh` 不再在宿主按年龄盲删，改为在渲染容器内执行 `gc-assets.mjs`（资产与 pin 清单都在容器内同一目录）；容器不在则跳过并记日志。
- 镜像 Dockerfile 带上 `gc-assets.mjs`；新增 `render-plane/test/gc-reference-aware.mjs` 自证：超龄被引用保留、超龄无引用才删、无 pin 状态不删。

## Impact

- `render-plane/server.mjs`、`render-plane/deploy/gc.sh`、`render-plane/Dockerfile`
- 新增 `render-plane/deploy/gc-assets.mjs`、`render-plane/test/gc-reference-aware.mjs`
- 测试：`render-plane/package.json` 与 `.github/workflows/ci.yml`

## Non-Goals

- 不改 TTL/配额口径与 sweep/evict 的既有内存内引用保护。
- 不改引擎与 composition 契约。
