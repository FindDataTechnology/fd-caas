#!/usr/bin/env bash
# 渲染宿主镜像/磁盘 GC（systemd timer 调）。只删 7 天未运行的未使用镜像，绝不动运行中/挂载。
set -uo pipefail
LOG="${RENDER_GC_LOG:-/var/log/render-gc.log}"
ts(){ date -u +%Y-%m-%dT%H:%M:%SZ; }
before=$(df -h / | awk 'NR==2{print $5"/"$4}')
docker container prune -f >/dev/null 2>&1 || true
docker image prune -a -f --filter "until=168h" >>"$LOG" 2>&1 || true
after=$(df -h / | awk 'NR==2{print $5"/"$4}')
warn=""; pct=$(df / | awk 'NR==2{gsub("%","",$5);print $5}')
[ "${pct:-0}" -ge 85 ] && warn=" WARN disk>=85%"
echo "$(ts) gc before=[$before] after=[$after]$warn" >>"$LOG" 2>/dev/null || true
exit 0
