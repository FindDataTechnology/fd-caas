# Tasks

## 1. 渲染链探针 + 归因（最快止血）

- [ ] 1.1 写宿主侧探针脚本：读 `localhost:8099/healthz` 的 `doctor`（Disk/Chrome/Version）+ 经 `vaas-net` POST 一个极小 composition 出片断言产物非空。验证：正常态 ok；人为 `docker stop` → unreachable；盘/doctor 模拟 → doctor:*；出片失败 → render-failed。
- [ ] 1.2 四态退出码 + 一行 reason 分类输出（unreachable / doctor:disk|chrome|engine / render-failed）。验证：负例分别命中。
- [ ] 1.3 登记 `chain-probes.json`（reader=host-timer, host=100.64.0.17）+ 工作区机检认该 kind；缺登记报红点名。验证：机检绿；删登记负例红。
- [ ] 1.4 定时读者：cheap9 systemd timer 每日跑，结果写台账/告警；`alert-delivery` 按 reason 分类出文案，无数据如实报。验证：degraded/down 真触发一条告警。

## 2. 盘/镜像自愈（防复发）

- [ ] 2.1 cheap9 systemd timer：每日 `docker image prune -a`，保留运行中容器镜像 + 最近 N 个 `vaas-render-plane` + 回滚清单；绝不删在跑/挂载。验证：dry-run 列表；真跑后盘下降且运行容器不受影响。
- [ ] 2.2 盘阈值早告警：读 `doctor.Disk`（或 healthz 增 `disk_free_gb`），越过阈值探针判 degraded 并点名；早于"渲染被拒"。验证：阈值夹具触发 degraded。

## 3. 可复现部署 + 回滚

- [ ] 3.1 固化 `render-plane/deploy/roll.sh <tag>`：记当前 tag→pull→停旧改名保留→起新(同 vaas-net/shm1g/restart)→健康检查→失败回滚。验证：用 0.10.2 tag 演练一次（含回滚），生产出片不中断。
- [ ] 3.2 `render-plane/deploy/RUNBOOK.md`：滚/回滚/盘满/引擎异常处置，含命令。验证：照 runbook 单命令可回滚。

## 4. 引擎版本确定性门纳入发布

- [ ] 4.1 `selftest.mjs` 进镜像（Dockerfile COPY test/）或在 roll.sh 用独立 runner 跑；`roll.sh` 上产前 MUST 过（版本断言 + 双跑字节一致）。验证：坏引擎/双跑不一致 → 阻上产。
- [ ] 4.2 CI：`image.yml` 出片后加一 job 跑 selftest（或文档化手跑为发布闸）。验证：CI 红灯能挡住不合格引擎。

## 5. 验收

- [ ] 5.1 事故复演：把盘填到阈值 → 探针 degraded + 告警（不再静默）；GC 后恢复 ok。
- [ ] 5.2 断网/停容器 → unreachable 告警；引擎版本不符 → doctor:engine 告警。
- [ ] 5.3 runbook 演练：升级→验证→回滚 全程命令化、出片不中断。
