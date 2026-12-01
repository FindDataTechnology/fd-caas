// server.mjs — render-page capability: a stateless HTTP job service that renders a
// lemo-style "render(t) page" to an mp4. Split the timeline into W parallel workers
// (fresh browser each → no chromium leak, faster), then concat. Reuses the render-plane
// image (chromium + ffmpeg + puppeteer-core); the page is the input — the browser/render
// is the capability, not baked into any consumer.
//
//   POST /v1/render-page  {style, root?, fps?, workers?, dur?, out?}  -> {ok,out,bytes,dur}
//   GET  /_health
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { execFile, execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WORKER = path.join(HERE, "render-seg.mjs");
const PORT = Number(process.env.RENDER_PAGE_PORT || 8098);

function readDur(root, style) {
  try { return JSON.parse(fs.readFileSync(path.join(root, "styles", style, "demo", "events.json"), "utf8")).dur; } catch { return null; }
}
function runWorker(root, style, fps, start, secs) {
  return new Promise((resolve, reject) => {
    const env = { ...process.env, LEMO_ROOT: root, FPS: String(fps), START: String(start), SECS: String(secs) };
    execFile(process.execPath, [WORKER, style], { env, maxBuffer: 1 << 24 }, (e) => e ? reject(e) : resolve());
  });
}

async function render(req) {
  const root = req.root || process.env.LEMO_ROOT || "/tmp/lemo";
  const style = req.style || "whiteboard";
  const fps = Number(req.fps || 12);
  const workers = Math.max(1, Math.min(8, Number(req.workers || 4)));
  const dur = Number(req.dur || readDur(root, style) || 111);
  const out = req.out || `/tmp/render-page-${style}.mp4`;
  // split into equal time ranges
  const seg = dur / workers;
  const jobs = [];
  for (let w = 0; w < workers; w++) {
    const start = +(w * seg).toFixed(3);
    const secs = +(Math.min(seg, dur - start)).toFixed(3);
    if (secs > 0) jobs.push(runWorker(root, style, fps, start, secs));
  }
  await Promise.all(jobs);
  // concat in order
  const segs = fs.readdirSync("/tmp").filter((f) => /^seg-\d+\.mp4$/.test(f)).sort();
  const list = "/tmp/render-page-concat.txt";
  fs.writeFileSync(list, segs.map((s) => `file /tmp/${s}`).join("\n") + "\n");
  execFileSync(process.env.FFMPEG || "ffmpeg", ["-y","-v","error","-f","concat","-safe","0","-i",list,"-c","copy",out],{stdio:"inherit"});
  const bytes = fs.statSync(out).size;
  segs.forEach((s) => { try { fs.rmSync(path.join("/tmp", s)); } catch {} });
  return { ok: true, out, bytes, dur, fps, workers };
}

const srv = http.createServer((req, res) => {
  if (req.method === "GET" && req.url.startsWith("/_health")) { res.writeHead(200); return res.end(JSON.stringify({ ok: true })); }
  if (req.method === "POST" && req.url.startsWith("/v1/render-page")) {
    let body = ""; req.on("data", (c) => (body += c));
    req.on("end", async () => {
      try {
        const r = await render(JSON.parse(body || "{}"));
        res.writeHead(200, { "content-type": "application/json" }); res.end(JSON.stringify(r));
      } catch (e) { res.writeHead(500, { "content-type": "application/json" }); res.end(JSON.stringify({ ok: false, error: String(e).slice(0, 400) })); }
    });
    return;
  }
  res.writeHead(404); res.end("nf");
});
srv.listen(PORT, "0.0.0.0", () => console.log(`render-page capability on :${PORT}`));
