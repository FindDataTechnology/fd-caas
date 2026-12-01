# lemo 代码片渲染 lane（change lemo-code-film-lane）
#
# 独立于 HyperFrames 的第二条「代码做片」lane：跑 lemo-opuscar 的 build.sh
# （HTML/canvas 逐帧 → mp4，无视频模型）。
# 底座与 render-plane 一致（node22 + system chromium + ffmpeg + CJK 字体），
# 这里用**公开** node:22 底座重建（CI builder 拉私有 ccr 基座会 auth 失败），再补 python/git。
#
# 不含 VAAS 业务代码、不碰账本、不改生成面。v1 只吃 2D 非 GPU 风格。
FROM node:22-bookworm-slim

USER root
ENV DEBIAN_FRONTEND=noninteractive

# 国内镜像换源 + 渲染底座（chromium/ffmpeg/CJK 字体）+ python/git
RUN set -eux; \
    for f in /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources; do \
      [ -f "$f" ] && sed -i 's|http://deb.debian.org|http://mirrors.ustc.edu.cn|g; s|http://security.debian.org|http://mirrors.ustc.edu.cn|g' "$f" || true; \
    done; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      chromium ffmpeg fonts-noto-cjk unzip ca-certificates curl \
      python3 python3-venv python3-pip git; \
    rm -rf /var/lib/apt/lists/*

# 钉 lemo commit 保证风格可复现（升级时改 LEMO_REF）
ARG LEMO_REF=main
RUN git clone https://github.com/lemomo-ai/lemo-opuscar.git /lemo/repo \
 && cd /lemo/repo && git checkout "$LEMO_REF"

WORKDIR /lemo/repo

# 渲染用系统 chromium / ffmpeg，不下载 lemo 自带浏览器
ENV PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    PUPPETEER_SKIP_DOWNLOAD=1 \
    HYPERFRAMES_BROWSER_PATH=/usr/bin/chromium \
    HYPERFRAMES_FFMPEG_PATH=/usr/bin/ffmpeg \
    LEMO_FETCH=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    NPM_CONFIG_REGISTRY=https://registry.npmmirror.com

# 构建期预建 venv（build.sh 用 .venv/bin/python）+ node 依赖；运行期尽量离线
RUN python3 -m venv .venv \
 && .venv/bin/pip install -q --upgrade pip \
 && .venv/bin/pip install -q numpy scipy soundfile soxr pillow requests
RUN (npm ci --omit=dev || npm install --omit=dev) 2>/dev/null || echo "[lemo-lane] npm install skipped/none"

COPY run.sh /usr/local/bin/lemo-run
RUN chmod +x /usr/local/bin/lemo-run

ENTRYPOINT ["/usr/local/bin/lemo-run"]
