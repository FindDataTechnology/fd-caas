# render-page — 代码片渲染能力（render(t) 页面 → mp4）

一个无状态 HTTP 作业服务，把 lemo 风格（任何暴露 `window.render(t)/DUR/READY` 的页面）逐帧渲染成 mp4。**浏览器/渲染是能力**（复用 render-plane 镜像：chromium+ffmpeg+puppeteer-core），**lemo 只是喂进来的页面**——不烘进任何消费者。

## 用法
```
# 在渲染能力容器内（/app 下，puppeteer-core 从 /app/node_modules 解析）
node /app/render-page/server.mjs            # 监听 :8098（RENDER_PAGE_PORT 可覆盖）

curl -s -XPOST localhost:8098/v1/render-page \
  -d '{"style":"whiteboard","root":"/tmp/lemo","fps":12,"workers":4}'
# -> {"ok":true,"out":"/tmp/render-page-whiteboard-<request-uuid>.mp4","bytes":...,"dur":111,"requestedDur":111,"fps":12,"workers":4,"segments":4}
# 缺段/成片时长不足 -> {"ok":false,"truncated":true,...}，且残片文件被删除
GET /_health -> {"ok":true,"checks":{...},"active":0,"outputs":0}
```

默认 `out` 每请求唯一（含 UUID），并发同风格渲染不会互相覆盖；显式传 `out` 时同一路径同一时刻只允许一个请求，后来的返回 `409 {"ok":false,"error":"output_in_use"}`。

## 并行
把时间轴按 `workers` 均分成多段，**每段一个新浏览器进程并发渲染**（避免长会话 chromium 进程泄漏），再 ffmpeg concat。workers 默认 4（上限 8）。

**段文件命名按整数序号**（`seg-0000.mp4`、`seg-0001.mp4`…），不按浮点起始时间——收集端正则为 `/^seg-\d+\.mp4$/`，`seg-27.75.mp4` 这类名字会被漏掉（历史上 111s/4 段只拼接第一段却返回 ok:true 的根因）。拼接前校验每个计划段都存在、并用 ffprobe 核对成片时长≈请求时长；任一不满足返回 `ok:false, truncated:true` 并删除残片。
自测：`node render-page/test/selftest.mjs`（无需浏览器，含旧命名残片被拒的负例）。
并发自测：`node render-page/test/concurrency.mjs`（同风格并发默认 out 互不覆盖；显式同 out 第二个返回 409）。

## 依赖/前提
- 页面 root 下 `styles/<style>/demo/` 存在且 `index.html` 暴露 `window.READY/DUR/render(t)`；字体等被 gitignore 的资源需先 `tools/fonts.sh` 备好。
- 镜像需 chromium + ffmpeg + puppeteer-core（render-plane 镜像已具备）。

## 未做
- 音频（旁白/配乐）不在此服务；由独立 Audio 能力（萬星 TTS）产出后与成片混流。
- 输出态目前落 `/tmp`；后续可返回字节流。
