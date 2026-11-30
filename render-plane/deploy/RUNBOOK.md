# 渲染面运维 Runbook（change harden-render-plane-ops）

渲染面 = cheap9(`100.64.0.17`) 宿主 docker 容器 `vaas-render`，自建网 `vaas-net`，
无宿主端口（VAAS 用 `http://vaas-render:8099`）。镜像 `ccr…/yizuo/vaas-render-plane:sha-*`。

## 每日自检（已自动化）
- `render-probe.timer`（09:20）：读 `/healthz` doctor( Disk/Chrome/engine ) + 一次极小真实出片。
  四态退出码 0 ok / 1 doctor:* / 2 unreachable / 3 render-failed，写 `/var/log/render-probe.log`。
- `render-gc.timer`（04:10）：`docker image prune -a --filter until=168h` + 盘阈值（≥85% 记 WARN）。

## 手动跑
```
sudo /opt/fd/render-probe/run-render-probe.sh   # 探针，看 exit code + /var/log/render-probe.log
sudo /opt/fd/render-gc/gc.sh                    # GC，看 /var/log/render-gc.log
```

## 升级引擎（确定性门 + 可回滚）
```
/opt/fd/render-gate/gate.sh ccr.ccs.tencentyun.com/yizuo/vaas-render-plane:sha-<new>  # 双渲比字节，必须 PASS
/opt/fd/render-plane/roll.sh   ccr.ccs.tencentyun.com/yizuo/vaas-render-plane:sha-<new> # 记旧 tag→起新→健康检查→失败自动回滚
```

## 回滚
`roll.sh` 失败会自动回滚；手动：按 roll.sh 打印的 `Rollback:` 命令
（`docker stop vaas-render && docker rm vaas-render && docker rename vaas-render-prev-<ts> vaas-render && docker start vaas-render`）。

## 盘满（曾经的停摆）
先 `sudo /opt/fd/render-gc/gc.sh` 腾空间；确认 `df -h /` 回落到 <85%；再跑一次探针应回 ok。
doctor 里 whisper/TTS/BGM/Docker 失败属可选出片特性，不影响基本出片；Disk/Chrome/Version 失败才是致命。

## 引擎坏 / 网络断
探针 `doctor:engine` / `doctor:chrome` / `unreachable` 分别对应；按类别处理，勿一律重启。
