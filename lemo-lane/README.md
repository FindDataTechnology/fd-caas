# lemo-lane — 代码片渲染 lane（lemo-opuscar）

把 [lemo-opuscar](https://github.com/lemomo-ai/lemo-opuscar) 的 **99 种「代码做片」风格**跑成 mp4 的一条独立渲染 lane。**不调用视频生成模型**——画面由代码（HTML/canvas）逐帧绘制，配 TTS 旁白、合成原声、字幕、混音。

> Why 独立 lane：lemo 每个风格是自带 `core/`（render/tts/asr/mix）+ 多 JS 模块 + 字体 + 音乐 + `build.sh` + python venv 的整包工程，**不能移植进 HyperFrames**（见 openspec change `lemo-code-film-lane` 与 memory）。HyperFrames 继续做模板/标准成片；本 lane 做艺术向代码片，两者互补。

## 依赖（镜像内已备）
node22 · system chromium · ffmpeg(≥7 理想) · CJK 字体（render-plane 底座）＋ python3-venv + numpy/scipy/soundfile/soxr/pillow（本镜像补）＋ 字体/采样库（运行时 `tools/fonts.sh` / `tools/fetch.sh` 拉取）。

## 用法
```sh
# 构建（经 fd-caas 出片 workflow: dispatch `lemo-lane.yml`）
# 运行（宿主如 cheap9）:
docker run --rm -v /tmp/lemo-out:/out <image> <style_slug>
# 例：
docker run --rm -v /tmp/lemo-out:/out ccr.ccs.tencentyun.com/yizuo/vaas-lemo-lane:<sha> chalkboard
# 产物：/out/<style_slug>.mp4
```

## v1 范围
只吃 **2D 非 GPU、非 ✦(需 image-gen) 风格**（候选：chalkboard / whiteboard / caption-news）。3D/WebGL/shader/HDRI/LiDAR/CAD 风格需 GPU 与额外包，后续加节点再做。

## 许可与署名
lemo-opuscar © 2026 **SecondFirst Pty Ltd (t/a LemoLab)**，按仓库 `LICENSE`/`REUSE.toml` **逐文件**授权（MIT / CC-BY / CC-BY-NC / CC0 / OFL 等）。用其代码/风格/素材出片**必须遵守对应许可并署名**；本镜像不内置任何需另行授权的素材。字体与采样库各自许可随来源一併署名。

## 已知待定（spike 时确认）
- `setup.sh deps` 是否强制下载浏览器（本镜像设 `PUPPETEER_SKIP_DOWNLOAD=1` + 系统 chromium）。
- render-plane 底座 ffmpeg 版本是否 ≥7（`mux.sh`/`loudnorm` 要求）；不足则装 ffmpeg7 静态包。
