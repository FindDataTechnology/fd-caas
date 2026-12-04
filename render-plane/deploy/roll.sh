#!/usr/bin/env bash
# 滚渲染面到指定镜像 tag（可回滚）。用法: roll.sh <ccr.../vaas-render-plane:sha-xxxx>
set -euo pipefail
TAG="${1:?usage: roll.sh <ccr.ccs.tencentyun.com/yizuo/vaas-render-plane:sha-xxxxxxx>}"
NAME="${RENDER_CONTAINER:-vaas-render}" NET="${RENDER_NETWORK:-vaas-net}" SHM="${RENDER_SHM:-1g}"
# 只发布到 loopback（或显式指定的内网/反代地址）；绝不再 -p 8099:8099 全网卡。
PUB="${RENDER_PUBLISH_ADDR:-127.0.0.1}"
TOKEN="${RENDER_TOKEN:-$(cat "${RENDER_TOKEN_FILE:-/dev/null}" 2>/dev/null || true)}"
[ -n "$TOKEN" ] || { echo "render token required: set RENDER_TOKEN or RENDER_TOKEN_FILE"; exit 2; }
GATE="${RENDER_GATE:-/opt/fd/render-gate/gate.sh}"
[ -x "$GATE" ] && { echo "== determinism gate =="; "$GATE" "$TAG" || { echo "gate failed — abort roll"; exit 2; }; }
echo "== pull $TAG =="; docker pull "$TAG" >/dev/null
OLD=$(docker inspect "$NAME" --format '{{.Config.Image}}' 2>/dev/null || echo NONE)
echo "== old image (rollback target): $OLD =="
TS=$(date +%Y%m%d%H%M); PREV="$NAME-prev-$TS"
docker stop "$NAME" >/dev/null && docker rename "$NAME" "$PREV"
docker run -d --name "$NAME" --network "$NET" --restart unless-stopped --shm-size "$SHM" \
  -e VAAS_RENDER_TOKEN="$TOKEN" \
  -e VAAS_RENDER_BIND=0.0.0.0 \
  -p "$PUB:8099:8099" "$TAG" >/dev/null
sleep 6
VER=$(docker exec "$NAME" node -e "fetch('http://localhost:8099/v1/version').then(r=>r.json()).then(x=>console.log(x.engine)).catch(()=>process.exit(1))" 2>/dev/null || true)
echo "== new engine: ${VER:-<none>} =="
if [ -z "$VER" ]; then
  echo "!! unhealthy — rolling back to $OLD"
  docker stop "$NAME" >/dev/null; docker rm "$NAME" >/dev/null; docker rename "$PREV" "$NAME"; docker start "$NAME" >/dev/null
  echo "rolled back ($OLD)"; exit 1
fi
echo "OK deployed $VER. Rollback: docker stop $NAME && docker rm $NAME && docker rename $PREV $NAME && docker start $NAME"
