# lemo 代码片渲染 lane（change lemo-code-film-lane）
#
# 独立于 HyperFrames 的第二条「代码做片」lane：跑 lemo-opuscar 的 build.sh
# （HTML/canvas 逐帧 → mp4，无视频模型）。复用现有 render-plane 底座
# （node22 + system chromium + ffmpeg + CJK 字体），只补 python3+git+pip。
#
# 不含 VAAS 业务代码、不碰账本、不改生成面。v1 只吃 2D 非 GPU 风格。
FROM ccr.ccs.tencentyun.com/yizuo/vaas-render-plane:sha-a0eeeb5

USER root
ENV DEBIAN_FRONTEND=noninteractive

# 国内镜像换源 + 仅补 python/git（chromium/ffmpeg/字体底座已有）
RUN set -eux; \
    for f in /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources; do \
      [ -f "$f" ] && sed -i 's|http://deb.debian.org|http://mirrors.ustc.edu.cn|g; s|http://security.debian.org|http://mirrors.ustc.edu.cn|g' "$f" || true; \
    done; \
    apt-get update; \
    apt-get install -y --no-install-recommends python3 python3-venv python3-pip git ca-certificates curl; \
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
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

# 构建期预建 repo 内 venv（build.sh 用 .venv/bin/python）与 node 依赖，运行期尽量离线
RUN python3 -m venv .venv \
 && .venv/bin/pip install -q --upgrade pip \
 && .venv/bin/pip install -q numpy scipy soundfile soxr pillow requests
RUN (npm ci --omit=dev || npm install --omit=dev) 2>/dev/null || echo "[lemo-lane] npm install skipped/none"

COPY run.sh /usr/local/bin/lemo-run
RUN chmod +x /usr/local/bin/lemo-run

ENTRYPOINT ["/usr/local/bin/lemo-run"]
