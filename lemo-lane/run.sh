#!/bin/sh
# lemo-run <style_slug> —— 用 lemo core/render/video.mjs 把某风格的**画面**逐帧渲染成 mp4。
# 本 spike 只证画面（代码逐帧）；语音/配乐属音频后处理，未内置。
set -eu
STYLE="${1:-whiteboard}"
cd /lemo/repo
D="styles/$STYLE/demo"
[ -d "$D" ] || { echo "[lemo-lane] no such style: $STYLE"; echo "available:"; ls styles | head -40; exit 2; }

echo "[lemo-lane] style=$STYLE node=$(node -v 2>/dev/null) ffmpeg=$(ffmpeg -version 2>/dev/null | head -1 | awk '{print $3}')"
echo "[lemo-lane] chromium-shell: $(ls node_modules/playwright-core/.local-browsers 2>/dev/null || echo '(checking)')"

mkdir -p "$D/out"
node core/render/video.mjs "$D" --fps 24 --workers 4 --out "$D/out/video24.mp4" 2>&1

OUT="$D/out/video24.mp4"
if [ -s "$OUT" ]; then
  mkdir -p /out; cp -f "$OUT" "/out/$STYLE.mp4"
  echo "[lemo-lane] OK -> /out/$STYLE.mp4  $(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "/out/$STYLE.mp4" 2>/dev/null)s  $(ffprobe -v error -show_entries stream=codec_name,width,height -of default=nw=1 "/out/$STYLE.mp4" 2>/dev/null | tr '\n' ' ')"
else
  echo "[lemo-lane] NO_OUTPUT — see logs above"; exit 4
fi
