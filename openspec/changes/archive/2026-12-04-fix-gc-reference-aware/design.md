# Design: fix-gc-reference-aware

## 约束

引用表 `activeAssetRefs` 活在本进程内存（mark 在 `sem.acquire()` 之前调用，故包含排队 pin），宿主上的 `gc.sh` 与任何新进程都读不到。资产的真实位置是渲染容器内的 `VAAS_RENDER_WORKDIR/assets`（生产 `docker run` 无宿主挂载），因此删除动作必须在容器内发生。

## 方案

1. **pin 清单落盘**：`markAssetRef`/`releaseAssetRef` 每次变更后把 `activeAssetRefs` 的键原子写（tmp + rename）到 `<assets>/.pinned`。清单只增不减地反映当前活动引用（含排队）。
2. **容器内引用感知 GC**：`gc-assets.mjs` 读 `.pinned`，只删「超龄且不在清单」的 64-hex 资产；`.pinned` 读不到时输出 `{ok:false,reason:"no-pin-state"}` 且不删。
3. **gc.sh 委托**：容器在跑时 `docker exec <name> node /app/gc-assets.mjs`，否则跳过；宿主不再触碰资产目录。
4. **失败方向**：任何不确定（容器不在、脚本未随镜像、pin 文件缺失/损坏）都退化为「不删」，只可能多占盘，不可能误删被引用资产。

## 取舍

- 选 pin 文件而非 HTTP 端点：无需给渲染面新增可触发删除的写接口、无需宿主可达容器端口，且天然可被同一目录的独立进程读取。
- 选容器内执行而非宿主：与资产真实落点一致；宿主上原本的 `find` 在生产是空转。
- 已知限制（shortcut）：pin 文件与资产在同一目录，只有该目录被宿主与容器共享时宿主侧才能直接读取；当前实现不依赖宿主共享，统一走容器内执行。

## 验证

- 新测试 `gc-reference-aware.mjs`：pin 落盘/清空、超龄被引用保留、超龄无引用删除、无 pin 状态不删。
- RED（改动前）：用 `origin/main:render-plane/deploy/gc.sh` 对同一夹具（超龄 A 在 `.pinned`、超龄 B 无引用）执行，A 被删；GREEN（改动后）：A 保留、B 删除。
