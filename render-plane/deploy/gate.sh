#!/usr/bin/env bash
# 引擎确定性门：起新镜像，同一 composition 双渲比 sha256，等价始不通过。用法: gate.sh <image:tag>
set -euo pipefail
TAG="${1:?usage: gate.sh <image:tag>}"
NAME="rp-gate-$$"
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --rm --name "$NAME" --shm-size=1g "$TAG" >/dev/null
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
sleep 6
JS='const html="<!doctype html><div data-composition-id=\"main\" data-start=\"0\" data-duration=\"0.5\" data-width=\"64\" data-height=\"64\" data-fps=\"5\"><div class=\"clip\" data-start=\"0\" data-duration=\"0.5\" data-track-index=\"0\" style=\"position:absolute;inset:0;background:#123\"></div></div>";fetch("http://localhost:8099/v1/render",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({job_id:"g"+Date.now(),fps:5,format:"mp4",composition:{html,assets:[]}})}).then(r=>r.arrayBuffer()).then(b=>console.log(require("crypto").createHash("sha256").update(Buffer.from(b)).digest("hex")+" "+b.byteLength)).catch(e=>{console.log("ERR");process.exit(1)})'
echo "== engine =="; docker exec "$NAME" node -e 'fetch("http://localhost:8099/v1/version").then(r=>r.json()).then(x=>console.log(x.engine))'
a=$(docker exec "$NAME" node -e "$JS"); b=$(docker exec "$NAME" node -e "$JS")
echo "run1=$a"; echo "run2=$b"
[ -n "$a" ] && [ "${a%% *}" != "ERR" ] && [ "$a" = "$b" ] && echo "GATE PASS" || { echo "GATE FAIL (empty or nondeterministic)"; exit 1; }
