# Proposal

## Why

渲染面（`vaas-render-plane`）是所有"代码生成视频"出片的**唯一生产执行体**，但它现在是"手工 + 静默"的：
- **部署不可复现**：跑在 cheap9 宿主的 `docker-compose`（`fd-caas/render-plane/docker-compose.yml`），**不在 GitOps/任何部署清单**里；滚版本、回滚全靠人手敲 `docker run`/改名容器。
- **无链探针、无告警 = 静默停摆**：`fd-infra-deploy/tools/chain-probes.json` 里**没有渲染链探针**。2026-12-01 实撞：cheap9 磁盘涨到 98%（882M 空）→ 渲染面 `/healthz` `doctor=degraded (Disk failed)` → `render_video` 返回「Free disk space before rendering」→ **整条视频链停摆，无任何告警**，直到换引擎时才被发现。
- **无自愈/GC**：宿主 docker 镜像无自动回收（doctor 里有 Docker/磁盘检查但没人读、没人处置），盘满会**复发**。
- 这违反本工作区硬约束 `closed-loop-must-have-probe-and-reader`：对外宣称"能出片"的链，MUST 有链探针（四态）+ 集群内定时读者，并登记 chain-probes。现在一条都没有。

## What Changes

- **渲染链进每日探针**：`chain-probes.json` 增渲染链探针——真调渲染面 `/healthz`（读 `doctor.Disk`/chrome/engine 版本）+ 打一次**极小真实 composition 出片**做端到端，四态退出码（ok/degraded/down/undetermined）；集群内定时读者 + 告警（`alert-delivery`）。**盘/引擎/出片任一不健康即告警**，不再静默。
- **宿主盘与镜像自愈**：渲染宿主定时 `docker image prune`（保最近 N 个含正在跑的）+ Disk 阈值信号接入探针/告警；盘低于阈值时探针判 degraded 并点名，杜绝"98% 无人知"。
- **部署可复现 + 版本门**：把渲染面纳入可复现部署（k8s Deployment 或脚本化 compose + systemd）+ runbook（滚/回滚命令化）；引擎交付 MUST 过 `render-plane/test/selftest.mjs`（引擎版本断言 + 双跑确定性）才可上产；升级路径文档化。
- **归因**：探针失败区分 `unreachable / doctor(disk|chrome|engine) / render-failed`，让读者一眼知道是"宿主盘满"还是"引擎坏"还是"网络断"——正是这次踩到的盲区。

## Capabilities

### New Capabilities

- `render-plane-operations`: 渲染面的可运营性——链探针（四态、读 doctor.Disk/chrome/engine + 极小真实出片）、定时读者与告警登记、宿主盘/镜像 GC 与阈值信号、可复现部署与引擎版本确定性门、故障归因分类。

## Impact

- `fd-caas/render-plane`：`/healthz` doctor 已提供信号（复用）；如需暴露更细的 disk 阈值/GC 状态，微调 healthz 字段。
- `fd-infra-deploy/tools/chain-probes.json` + 读者 CronJob：新增渲染链探针与每日读者（跨仓）。
- `fd-infra-deploy/all-services`（或 `fd-caas/deploy`）：渲染面可复现部署清单 + runbook（当前宿主手工，这是最大改动面）。
- 宿主 cheap9：GC 定时任务（保 N 镜像 + 盘阈值）。
- 引擎发布闸：`render-plane/test/selftest.mjs` 纳入上产前置。

## Non-Goals

- 不改渲染面 HTML→mp4 引擎与 composition 契约（那是 `hyperframes-video-renderer`）。
- 不做"更好看"的动效（另属创意迭代）。
- 不在这条变更里接数据源/剧创消费者。
