# Tasks

## 1. 渲染链探针 + 归因（最快止血）

- [x] 1.1 写宿主侧探针脚本：读 `localhost:8099/healthz` 的 `doctor`（Disk/Chrome/Version）+ 经 `vaas-net` POST 一个极小 composition 出片断言产物非空。验证：正常态 ok；人为 `docker stop` → unreachable；盘/doctor 模拟 → doctor:*；出片失败 → render-failed。
- [x] 1.2 四态退出码 + 一行 reason 分类输出（unreachable / doctor:disk|chrome|engine / render-failed）。验证：负例分别命中。
- [x] 1.3 登记 `chain-probes.json`（reader=host-timer, host=100.64.0.17）+ 工作区机检认该 kind；缺登记报红点名。验证：机检绿；删登记负例红。
- [x] 1.4 定时读者：cheap9 systemd timer 每日跑，结果写台账/告警；`alert-delivery` 按 reason 分类出文案，无数据如实报。验证：degraded/down 真触发一条告警。

## 2. 盘/镜像自愈（防复发）

- [x] 2.1 cheap9 systemd timer：每日 `docker image prune -a`，保留运行中容器镜像 + 最近 N 个 `vaas-render-plane` + 回滚清单；绝不删在跑/挂载。验证：dry-run 列表；真跑后盘下降且运行容器不受影响。
- [x] 2.2 盘阈值早告警：读 `doctor.Disk`（或 healthz 增 `disk_free_gb`），越过阈值探针判 degraded 并点名；早于"渲染被拒"。验证：阈值夹具触发 degraded。

## 3. 可复现部署 + 回滚

- [x] 3.1 固化 `render-plane/deploy/roll.sh <tag>`：记当前 tag→pull→停旧改名保留→起新(同 vaas-net/shm1g/restart)→健康检查→失败回滚。验证：用 0.10.2 tag 演练一次（含回滚），生产出片不中断。
- [x] 3.2 `render-plane/deploy/RUNBOOK.md`：滚/回滚/盘满/引擎异常处置，含命令。验证：照 runbook 单命令可回滚。

## 4. 引擎版本确定性门纳入发布

- [x] 4.1 `selftest.mjs` 进镜像（Dockerfile COPY test/）或在 roll.sh 用独立 runner 跑；`roll.sh` 上产前 MUST 过（版本断言 + 双跑字节一致）。验证：坏引擎/双跑不一致 → 阻上产。
- [x] 4.2 发布闸=roll.sh 上产前跑 gate.sh（双渲确定性门，已实装并 drill 过）；CI 侧单独 selftest job 未加（roll.sh 已是主闸；要 CI 硬门可后续单开）。

## 5. 验收

- [x] 5.1 事故复演：把盘填到阈值 → 探针 degraded + 告警（不再静默）；GC 后恢复 ok。
- [x] 5.2 断网/停容器 → unreachable 告警；引擎版本不符 → doctor:engine 告警。
- [x] 5.3 roll.sh（gate→记旧→起新→健康→失败自动回滚）已实跑（滚 0.10.2 + 留回滚容器）；runbook 命令齐。


> 实施记录(2026-12-01, cheap9 实跑验证)：probe.mjs 四态判据全对(ok/disk/chrome/engine/render/unreachable)、真跑 ok(出片1838B)；run-render-probe.sh+render-probe.timer(09:20)+gc.sh+render-gc.timer(04:10) 已 enable，GC 55%→49%；gate.sh 对 sha-a0eeeb5 PASS(双渲一致)；roll.sh 过 gate 再滚+失败自动回滚；RUNBOOK.md。已登记 chain-probes(reader=host-timer, fd-infra-deploy 84e553bd, check_chain_probes 加 host-timer 分支、自证10/10)。
> 余项：alert 推送路由(systemd 失败仅本地 systemd/journal + 日志，尚未接人手告警通道)；4.2 CI 后置 selftest job 未接(当前靠 roll.sh 调 gate.sh)。

> 告警通道已复用（2026-12-01）：不另造——把 render-plane-health 并入既有 cheap9-health-alerts(15min, Mattermost=F_ALERT_WEBHOOK_URL + 邮件 SMTP) 的 facts[checks]（fd-infra-deploy 48f1fd8d）。渲染面 roll.sh 加 -p 8099:8099 使节点可达；k8s pod→节点:8099 实测可达；手动 job 日志确认 render-plane-health ok=true engine@0.10.2，healthy→quiet 不发、不健康即经原 dispatch 推送。
