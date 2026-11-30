#!/usr/bin/env bash
# 渲染链每日探针（systemd oneshot 调）。四态退出码；失败写日志+stderr。
set -uo pipefail
CONTAINER="${RENDER_CONTAINER:-vaas-render}"
PROBE="${PROBE_FILE:-/opt/fd/render-probe/probe.mjs}"
LOG="${RENDER_PROBE_LOG:-/var/log/render-probe.log}"
ts(){ date -u +%Y-%m-%dT%H:%M:%SZ; }
log(){ mkdir -p "$(dirname "$LOG")"; echo "$(ts) $*" >> "$LOG" 2>/dev/null || true; }
if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
  log "exit=2 unreachable: no container $CONTAINER"; echo "RENDER PROBE: unreachable (no container $CONTAINER)" >&2; exit 2
fi
out=$(docker exec -i -e PROBE_RENDER_URL=http://localhost:8099 "$CONTAINER" node - < "$PROBE" 2>&1); code=$?
log "exit=$code $out"
[ $code -ne 0 ] && echo "RENDER PROBE FAIL exit=$code :: $out" >&2
exit $code
