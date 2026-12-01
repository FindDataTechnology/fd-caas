# lemo 代码片渲染 lane（change lemo-code-film-lane）—— 画面渲染版（spike）
#
# 证明：lemo 风格的画面是「代码逐帧渲染」——用其 core/render/video.mjs（playwright 逐帧）
# 把一个风格的画面渲成 mp4。语音/配乐是**另做的音频后处理**，先不烘（第一次 proof 只证画面）。
# 依赖：system 底座 + ffmpeg7 + node 依赖 + playwright 浏览器（setup.sh deps core 安装）+ 字体。
FROM node:22-bookworm-slim

USER root
ENV DEBIAN_FRONTEND=noninteractive

RUN set -eux; \
    for f in /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources; do \
      [ -f "$f" ] && sed -i 's|http://deb.debian.org|http://mirrors.ustc.edu.cn|g; s|http://security.debian.org|http://mirrors.ustc.edu.cn|g' "$f" || true; \
    done; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      chromium ffmpeg fonts-noto-cjk unzip xz-utils ca-certificates curl \
      python3 python3-venv python3-pip git \
      libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
      libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
      libasound2 libpango-1.0-0 libcairo2 libx11-6 libxext6 libxi6; \
    rm -rf /var/lib/apt/lists/*

# ffmpeg 7 静态（编码/封装要求 ≥7；bookworm 自带 5.1）
RUN set -eux; \
    curl -fsSL https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz -o /tmp/ff.txz; \
    mkdir -p /tmp/ff; tar -C /tmp/ff --strip-components=1 -xf /tmp/ff.txz; \
    install -m755 /tmp/ff/ffmpeg /tmp/ff/ffprobe /usr/local/bin/; \
    rm -rf /tmp/ff /tmp/ff.txz; /usr/local/bin/ffmpeg -version | head -1

ARG LEMO_REF=main
RUN git clone https://github.com/lemomo-ai/lemo-opuscar.git /lemo/repo \
 && cd /lemo/repo && git checkout "$LEMO_REF"

WORKDIR /lemo/repo
ENV PATH=/usr/local/bin:$PATH \
    PUPPETEER_SKIP_DOWNLOAD=1 \
    PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    NPM_CONFIG_REGISTRY=https://registry.npmmirror.com

# core 依赖：npm 包 + playwright chromium-headless-shell（逐帧渲染用）+ python core（数值/图像）
RUN sh plugin/skills/lemo-opuscar/scripts/setup.sh deps 2>&1 | tail -30
# 字体（画面里要字体名解析）
RUN (cd styles/whiteboard/demo && sh tools/fonts.sh 2>&1 | tail -5) || echo "[lemo-lane] fonts non-fatal"

COPY run.sh /usr/local/bin/lemo-run
RUN chmod +x /usr/local/bin/lemo-run

ENTRYPOINT ["/usr/local/bin/lemo-run"]
