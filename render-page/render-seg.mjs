// render-seg.mjs — render ONE time-range [START, START+SECS) of a lemo-style page to an mp4.
// Worker of the render-page capability; a fresh browser per invocation avoids the long-session
// chromium leak. Env: LEMO_ROOT, FPS, START, SECS, SEGIDX, SEGDIR, CHROME, FFMPEG. argv[2] = style slug.
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import puppeteer from "puppeteer-core";

const ROOT = process.env.LEMO_ROOT || "/tmp/lemo";
const STYLE = process.argv[2] || "whiteboard";
const FPS = Number(process.env.FPS || 12);
const START = Number(process.env.START || 0);
const SECS = Number(process.env.SECS || 20);
const PORT = Number(process.env.PORT || (9000 + Math.floor(Math.random() * 900)));

const MIME = { ".html":"text/html",".js":"text/javascript",".mjs":"text/javascript",".json":"application/json",".css":"text/css",".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".svg":"image/svg+xml",".webp":"image/webp",".woff2":"font/woff2",".woff":"font/woff",".ttf":"font/ttf",".otf":"font/otf",".wasm":"application/wasm",".mp3":"audio/mpeg",".wav":"audio/wav" };
const srv = http.createServer((req, res) => {
  let p = decodeURIComponent(req.url.split("?")[0]); let f = path.join(ROOT, p);
  try { if (fs.existsSync(f) && fs.statSync(f).isDirectory()) f = path.join(f, "index.html"); } catch {}
  fs.readFile(f, (e, b) => { if (e){res.writeHead(404);res.end("nf");return;} res.writeHead(200,{"content-type":MIME[path.extname(f)]||"application/octet-stream"}); res.end(b); });
});
await new Promise((r) => srv.listen(PORT, "127.0.0.1", r));
const browser = await puppeteer.launch({ executablePath: process.env.CHROME || "/usr/bin/chromium", headless: "new",
  args: ["--no-sandbox","--disable-gpu","--disable-dev-shm-usage","--force-device-scale-factor=1"] });
const page = await browser.newPage();
await page.setViewport({ width: 1920, height: 1080 });
page.on("pageerror", (e) => console.log("PAGE_EXC", String(e).slice(0,120)));
await page.goto(`http://127.0.0.1:${PORT}/styles/${STYLE}/demo/index.html`, { waitUntil: "load", timeout: 45000 });
await page.waitForFunction('window.READY===true && typeof window.DUR==="number"', { timeout: 30000 });
const dur = await page.evaluate(() => window.DUR);
const end = Math.min(START + SECS, dur);
const n = Math.max(0, Math.round((end - START) * FPS));
const outdir = `${process.env.SEGDIR || "/tmp"}/frames-${START}`;
fs.rmSync(outdir, { recursive: true, force: true }); fs.mkdirSync(outdir, { recursive: true });
console.log(`SEG start=${START} end=${end} dur=${dur} fps=${FPS} frames=${n}`);
for (let i = 0; i < n; i++) {
  await page.evaluate((tt) => window.render(tt), START + i / FPS);
  await page.screenshot({ path: `${outdir}/f_${String(i).padStart(5,"0")}.jpg`, type: "jpeg", quality: 85 });
  if (i % 50 === 0) console.log("frame", i, "/", n);
}
await browser.close(); srv.close();
// Name segments by their integer index (disc), never by the float START:
// the collector matches /^seg-\d+\.mp4$/ and a float name (seg-27.75.mp4) would be dropped.
const SEGIDX = Number(process.env.SEGIDX ?? 0);
const out = `${process.env.SEGDIR || "/tmp"}/seg-${String(SEGIDX).padStart(4,"0")}.mp4`;
execFileSync(process.env.FFMPEG || "ffmpeg", ["-y","-framerate",String(FPS),"-i",`${outdir}/f_%05d.jpg`,"-c:v","libx264","-pix_fmt","yuv420p","-movflags","+faststart",out],{stdio:"inherit"});
console.log("SEG_OK", out);
