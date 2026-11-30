# Design

## Context

- 渲染面现网：cheap9(`100.64.0.17`) 宿主 docker `vaas-render`，接入自建网 `vaas-net`（192.168.16.x，无宿主端口，VAAS 用 `http://vaas-render:8099` 访问）；镜像 `ccr…/yizuo/vaas-render-plane:sha-*`；`/healthz` 已含 `doctor` 检查（Version/Node/FFmpeg/FFprobe/Chrome/Memory/Disk），Disk 满时 doctor 失败、VAAS 拒绝出片（"Free disk space before rendering"）。
- 部署源：`fd-caas/render-plane/docker-compose.yml` + `deploy/*`；现网以宿主手工 docker 运行，不在 GitOps。
- 事故（2026-12-01）：cheap9 盘 98% → doctor.Disk 失败 → 渲染停摆、无告警；`docker image prune` 腾 15.9GB 恢复。
- 工作区约束 `closed-loop-must-have-probe-and-reader`：能出片的链需链探针 + 定时读者 + 登记。

## Goals / Non-Goals

**Goals**：每日探针（doctor+极小真实出片，四态、归因）；GC+阈值早告警；可复现部署/回滚 + runbook；引擎升版确定性门。
**Non-Goals**：改引擎/契约；动效优化；接消费者；把这台渲染面强行迁 k8s（v1 用脚本化 compose，迁移另议，避免迁移本身引发同类停摆）。

## Decisions

### D1 探针位置：在 cheap9 宿主/`vaas-net` 内求值（渲染面不对 k8s 暴露也可探）
渲染面在 docker bridge，k8s 读者直达不了。故探针为**宿主侧脚本**（cheap9 systemd timer / cron）：
- `docker exec vaas-render node -e 'fetch(localhost:8099/healthz)'` 读 doctor；
- `docker run --rm --network vaas-net <curl/node img> POST /v1/render 一个极小 composition`（1 帧/极短）断言产物非空；
- 输出四态退出码 + 一行归因（unreachable/doctor:disk|chrome|engine/render-failed）。
登记进 `chain-probes.json`，`reader.kind=host-timer`、`host=100.64.0.17`；工作区机检认这种 reader（或加此 kind）。
- 备选：给渲染面绑 `100.64.0.17:8099`(tailnet) 让 k8s 读者可探——否决为载体变更面，v1 宿主探针更稳。

### D2 GC + 阈值早告警
- cheap9 systemd timer 每日 `docker image prune -a`（保留正在运行容器的镜像 + 最近 N 个 `vaas-render-plane`），不删挂载/在跑。
- 盘阈值：`/healthz doctor.Disk` 已有；探针读到 degraded 即告警（"涨满前"）。若需更早，healthz 加 `disk_free_gb` 字段供探针按阈值判。
- 防误删：GC 只 prune 未使用镜像；绝不 `rm -rf snapshots` 类（cheap4 事故教训）。

### D3 可复现部署（脚本化 compose + runbook，不迁 k8s）
- 把现网 `docker run` 固化为仓内脚本 `render-plane/deploy/roll.sh <tag>`：记录当前 tag、`docker pull`、停旧改名保留、起新（同 `--network vaas-net --shm-size=1g --restart unless-stopped`）、健康检查、失败回滚；配 `RUNBOOK.md`。
- 保持运行姿态来自镜像 env（不动）；不在迁移上冒险。未来 k8s 化另议。

### D4 引擎升版确定性门
`render-plane/test/selftest.mjs`（版本断言 + 双跑字节一致）纳入发布闸：CI（`image.yml` 后置 job `docker run <img> node test/selftest.mjs`，需把 test 打进镜像或独立 runner）或在 `roll.sh` 上产前跑；未过不许替生产。

### D5 归因与告警
探针四态 + reason 分类透传给读者；`alert-delivery` 按类别出不同文案（disk/chrome/engine/render/网络）。无数据/未配置如实报"无数据"，不静默通过（沿 `census-vs-gate` 纪律）。

## Risks / Trade-offs

- 探针在宿主跑（非 k8s 统一读者）——与既有读者形态不同，需 chain-probes 认 `host-timer` kind；否则退化为"手动跑"（不接受）。
- GC 若配错保留数可能删掉需回滚的镜像——保留最近 N + 正在跑 + 明确"回滚镜像清单"双保险。
- 迁移 k8s 风险 > 收益（正是本次事故形态），v1 明确不迁。
- 探针真实出片极小但要计费/占 chrome——用最短帧、最低成本，且属本地渲染 0 上游成本。

## Migration / Rollout

先 D1 探针 + D5 归因（最快止血：以后再停摆会告警）→ D2 GC（防复发）→ D3 脚本化部署 + runbook（可复现回滚）→ D4 版本门纳入发布。灰度：探针与既有手动并存，读者稳定后转每日。
