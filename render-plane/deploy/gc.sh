#!/usr/bin/env bash
# 渲染宿主镜像/磁盘 GC（systemd timer 调）。只删 7 天未运行的未使用镜像，绝不动运行中/挂载。
set -uo pipefail
LOG="${RENDER_GC_LOG:-/var/log/render-gc.log}"
# 资产目录与渲染面共用同一 TTL/配额口径（server 内按引用保护，shell 只清超龄）。
ASSET_DIR="${VAAS_RENDER_ASSET_DIR:-${VAAS_RENDER_WORKDIR:-/tmp/vaas-render}/assets}"
ASSET_TTL_H="${VAAS_RENDER_ASSET_TTL_H:-168}"
ts(){ date -u +%Y-%m-%dT%H:%M:%SZ; }
before=$(df -h / | awk 'NR==2{print $5"/"$4}')
docker container prune -f >/dev/null 2>&1 || true
docker image prune -a -f --filter "until=168h" >>"$LOG" 2>&1 || true
# 超龄资产：TTL 按**文件年龄**，不是作业年龄。server 内 sweep/evict 有活动引用保护，
# shell 这边看不到内存里的引用表；一个跨过 TTL 仍在跑的作业（远超默认 600s 超时）
# 其资产可能被这里删掉。接受该风险：TTL 默认 7 天，属异常长作业。
asset_before="0B/0"; asset_after="0B/0"
if [ -d "$ASSET_DIR" ]; then
  asset_before="$(du -sh "$ASSET_DIR" 2>/dev/null | awk '{print $1}')/$(find "$ASSET_DIR" -maxdepth 1 -type f 2>/dev/null | wc -l | tr -d ' ')"
  find "$ASSET_DIR" -maxdepth 1 -type f -mmin +$((ASSET_TTL_H * 60)) -delete 2>/dev/null || true
  asset_after="$(du -sh "$ASSET_DIR" 2>/dev/null | awk '{print $1}')/$(find "$ASSET_DIR" -maxdepth 1 -type f 2>/dev/null | wc -l | tr -d ' ')"
fi
after=$(df -h / | awk 'NR==2{print $5"/"$4}')
warn=""; pct=$(df / | awk 'NR==2{gsub("%","",$5);print $5}')
[ "${pct:-0}" -ge 85 ] && warn=" WARN disk>=85%"
echo "$(ts) gc before=[$before] after=[$after] assets=[$asset_after] (before=$asset_before ttl=${ASSET_TTL_H}h dir=$ASSET_DIR)$warn" >>"$LOG" 2>/dev/null || true
exit 0
