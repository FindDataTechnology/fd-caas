#!/usr/bin/env bash
# 渲染宿主镜像/磁盘 GC（systemd timer 调）。只删 7 天未运行的未使用镜像，绝不动运行中/挂载。
set -uo pipefail
LOG="${RENDER_GC_LOG:-/var/log/render-gc.log}"
NAME="${RENDER_CONTAINER:-vaas-render}"
ts(){ date -u +%Y-%m-%dT%H:%M:%SZ; }
before=$(df -h / | awk 'NR==2{print $5"/"$4}')
docker container prune -f >/dev/null 2>&1 || true
docker image prune -a -f --filter "until=168h" >>"$LOG" 2>&1 || true
# 资产 TTL 回收必须引用感知：引用表（含排队 pin）在 server 进程内存，由每个 server 实例写
# <assets>/.pinned.<instanceId>。在容器内跑 gc-assets.mjs 读所有实例 pin 的并集，删超龄资产，
# 被引用的一律保留；容器不在、pin 状态缺失/不可信时不删（保守），绝不再按文件年龄盲删。
if docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null | grep -q true; then
  asset="$(docker exec "$NAME" node /app/gc-assets.mjs 2>/dev/null || echo '{"ok":false,"reason":"exec-failed"}')"
else
  asset='{"ok":false,"reason":"container-not-running"}'
fi
after=$(df -h / | awk 'NR==2{print $5"/"$4}')
warn=""; pct=$(df / | awk 'NR==2{gsub("%","",$5);print $5}')
[ "${pct:-0}" -ge 85 ] && warn=" WARN disk>=85%"
echo "$(ts) gc before=[$before] after=[$after] assets=[$asset]$warn" >>"$LOG" 2>/dev/null || true
exit 0
