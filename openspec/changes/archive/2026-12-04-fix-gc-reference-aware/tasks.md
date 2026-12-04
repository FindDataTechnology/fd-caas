# Tasks: fix-gc-reference-aware

## tasks

### T1 引用状态可跨进程读取

- [x] T1.1 `server.mjs`：`markAssetRef`/`releaseAssetRef` 变更后原子写 `<assets>/.pinned`（tmp+rename）；目录未就绪时静默（GC 侧保守不删）。验证：测试断言 mark 后含 sha、release 后清空。

### T2 引用感知的资产 GC

- [x] T2.1 新增 `render-plane/deploy/gc-assets.mjs`：删「超龄且不在 `.pinned`」的资产；无 pin 清单输出 `ok:false` 且不删。验证：超龄被引用保留、超龄无引用删除、无 pin 不删。
- [x] T2.2 `gc.sh`：删除宿主侧 `find -mmin -delete`，改为容器内在跑时 `docker exec node /app/gc-assets.mjs`，否则跳过。验证：假 docker 夹具下新脚本保留被引用、删除无引用。
- [x] T2.3 `Dockerfile` COPY `deploy/gc-assets.mjs` 到 `/app/gc-assets.mjs`。

### T3 自证与接线

- [x] T3.1 新增 `render-plane/test/gc-reference-aware.mjs`，接入 `render-plane/package.json` 与 `.github/workflows/ci.yml`。验证：本地全绿。
- [x] T3.2 RED 对照：`origin/main` 旧 `gc.sh` 对同一夹具删除被引用超龄资产；新版本保留。证据记入 design.md。

### T4 验收

- [x] T4.1 `node render-plane/test/asset-quota.mjs && node render-plane/test/asset-queue-pin.mjs && node render-plane/test/gc-reference-aware.mjs` 全绿。
- [x] T4.2 `openspec validate fix-gc-reference-aware --strict` 通过；归档。
