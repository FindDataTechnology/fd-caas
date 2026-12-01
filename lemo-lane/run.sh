#!/bin/sh
# lemo-run <style_slug> — render one lemo-opuscar style to an mp4 in this container.
# v1: 2D non-GPU styles only. Output goes to /out/<slug>.mp4 (and styles/<slug>/<slug>.mp4).
set -eu
STYLE="${1:-chalkboard}"
cd /lemo/repo

if [ ! -d "styles/$STYLE" ]; then
  echo "[lemo-lane] no such style: $STYLE"; echo "[lemo-lane] available:"; ls styles | head -60; exit 2
fi

export PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium PUPPETEER_SKIP_DOWNLOAD=1
export PATH="/lemo/repo/.venv/bin:$PATH"

echo "[lemo-lane] style=$STYLE"
echo "[lemo-lane] have: node=$(node -v 2>/dev/null) ffmpeg=$(ffmpeg -version 2>/dev/null | head -1 | cut -d' ' -f3) chromium=$(/usr/bin/chromium --version 2>/dev/null) py=$(python3 -V 2>&1)"

# 1) core deps (idempotent; DO NOT download a browser — use system chromium). Non-fatal: image prebuilt venv/npm.
sh plugin/skills/lemo-opuscar/scripts/setup.sh deps 2>&1 | tail -15 || echo "[lemo-lane] setup.sh deps: non-fatal"

# 2) a small sample library for music scoring (freepats). Non-fatal.
sh tools/fetch.sh instruments freepats 2>&1 | tail -6 || echo "[lemo-lane] sample lib: skipped"

# 3) build the film. build.sh lives at styles/<slug>/demo/build.sh (most styles) or styles/<slug>/build.sh.
BS="styles/$STYLE/demo/build.sh"; [ -f "$BS" ] || BS="styles/$STYLE/build.sh"
[ -f "$BS" ] || { echo "[lemo-lane] no build.sh for $STYLE"; exit 3; }
sh "$BS" 2>&1 | tail -50

OUT=$(ls -1 styles/$STYLE/*.mp4 2>/dev/null | head -1 || true)
if [ -n "$OUT" ]; then
  mkdir -p /out; cp -f "$OUT" "/out/$STYLE.mp4"
  echo "[lemo-lane] OK -> /out/$STYLE.mp4 ($(ffprobe -v error -show_entries format=duration -of default=nw=1:nk=1 "/out/$STYLE.mp4" 2>/dev/null)s)"
else
  echo "[lemo-lane] NO OUTPUT — see logs above"; exit 4
fi
