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
import { randomUUID, timingSafeEqual } from "node:crypto";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WORKER = process.env.RENDER_PAGE_WORKER || path.join(HERE, "render-seg.mjs");
const PORT = Number(process.env.RENDER_PAGE_PORT || 8098);
// 默认只听 loopback；对外一律走反代/内网地址。
const BIND = process.env.RENDER_PAGE_BIND || "127.0.0.1";
const TOKEN = process.env.RENDER_PAGE_TOKEN || "";
// 调用方给的 root/out 只能落在这些目录内：root 限素材根，out 限输出目录。
const ROOT_BASE = path.resolve(process.env.RENDER_PAGE_ROOT_BASE || process.env.LEMO_ROOT || "/tmp/lemo");
const OUT_DIR = path.resolve(process.env.RENDER_PAGE_OUT_DIR || "/tmp");
const STYLE_RE = /^[A-Za-z0-9_-]{1,64}$/;
const MAX_BODY_BYTES = Math.max(1, Number(process.env.RENDER_PAGE_MAX_BODY_BYTES || 1024 * 1024));

// An explicit out is owned by one request at a time; default outs are unique.
const inFlightOut = new Map();
let active = 0;

function badRequest(message) {
  return Object.assign(new Error(message), { status: 400 });
}

function realDir(p) {
  try { return fs.realpathSync(p); } catch { return null; }
}

function inside(base, p) {
  return p === base || p.startsWith(base + path.sep);
}

// Resolve caller-controlled paths inside their allowed roots; reject escapes
// (absolute outside, `..`, symlink escapes, non-whitelisted style).
export function resolvePaths(req) {
  const style = String(req.style || "whiteboard");
  if (!STYLE_RE.test(style)) throw badRequest(`invalid style: ${style}`);

  const rootBase = realDir(ROOT_BASE);
  if (!rootBase) throw badRequest(`root base missing: ${ROOT_BASE}`);
  const rootLex = path.resolve(ROOT_BASE, req.root || ROOT_BASE);
  const root = realDir(rootLex);
  if (!root || !inside(rootBase, root)) {
    throw badRequest(`root escapes allowed base: ${req.root}`);
  }

  const outBase = realDir(OUT_DIR);
  if (!outBase) throw badRequest(`out dir missing: ${OUT_DIR}`);
  const out = path.resolve(OUT_DIR, req.out || `render-page-${style}-${randomUUID()}.mp4`);
  if (!inside(OUT_DIR, out)) throw badRequest(`out escapes allowed dir: ${req.out}`);
  // 文件本身可能是符号链接：父目录与（若存在）目标都要落在真实 OUT_DIR 内。
  const parent = realDir(path.dirname(out));
  const target = fs.existsSync(out) ? realDir(out) : parent;
  if (!parent || !inside(outBase, parent) || !target || !inside(outBase, target)) {
    throw badRequest(`out escapes allowed dir through symlink: ${req.out}`);
  }
  return { root, style, out };
}

export function authorized(headers) {
  if (!TOKEN) return false;
  const m = /^Bearer\s+(.+)$/i.exec(headers.authorization || "");
  const got = m ? m[1] : headers["x-render-token"];
  if (typeof got !== "string") return false;
  const a = Buffer.from(got);
  const b = Buffer.from(TOKEN);
  return a.length === b.length && timingSafeEqual(a, b);
}

function readDur(root, style) {
  try { return JSON.parse(fs.readFileSync(path.join(root, "styles", style, "demo", "events.json"), "utf8")).dur; } catch { return null; }
}
function runWorker(root, style, fps, start, secs, segdir, idx) {
  return new Promise((resolve, reject) => {
    const env = { ...process.env, LEMO_ROOT: root, FPS: String(fps), START: String(start), SECS: String(secs), SEGIDX: String(idx), SEGDIR: segdir };
    execFile(process.execPath, [WORKER, style], { env, maxBuffer: 1 << 24 }, (e) => e ? reject(e) : resolve());
  });
}

// Split [0,dur) into one integer-indexed range per worker. Index (not the float
// start) is what names the segment file, so the collector's int regex finds it.
export function planSegments(dur, workers) {
  const seg = dur / workers;
  const plan = [];
  for (let w = 0; w < workers; w++) {
    const start = +(w * seg).toFixed(3);
    const secs = +(Math.min(seg, dur - start)).toFixed(3);
    if (secs > 0) plan.push({ idx: w, start, secs });
  }
  return plan;
}

// Collect this request's segments by integer index. The name is seg-<idx>.mp4;
// a float-time name (seg-27.75.mp4) intentionally does NOT match.
export function listSegments(segdir) {
  return fs.readdirSync(segdir).filter((f) => /^seg-\d+\.mp4$/.test(f)).sort();
}

// Every planned index must have produced a file; otherwise the concat would be
// a silent fragment.
export function validateSegments(segs, plan) {
  const have = new Set(segs.map((f) => Number(/^seg-(\d+)\.mp4$/.exec(f)[1])));
  const missing = plan.map((p) => p.idx).filter((i) => !have.has(i));
  return { ok: missing.length === 0, missing, count: segs.length, expected: plan.length };
}

// Concat output must span the requested timeline (allow one frame per segment
// of rounding + container slack).
export function durationOk(requested, actual, fps, workers = 1) {
  return Number.isFinite(actual) && Math.abs(actual - requested) <= Math.max(1, workers / fps);
}

function probeDur(file) {
  try {
    const out = execFileSync(process.env.FFPROBE || "ffprobe", ["-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",file]);
    return Number(String(out).trim());
  } catch { return NaN; }
}

export function clean(segdir, out) {
  try { fs.rmSync(segdir, { recursive: true, force: true }); } catch {}
  // A truncated product must not survive to be shipped as a clip.
  if (out) { try { fs.rmSync(out, { force: true }); } catch {} }
}

export async function render(req) {
  const { root, style, out } = resolvePaths(req);
  const fps = Number(req.fps || 12);
  const workers = Math.max(1, Math.min(8, Number(req.workers || 4)));
  const dur = Number(req.dur || readDur(root, style) || 111);
  const segdir = `/tmp/rp-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
  let wroteOut = false;
  try {
    fs.mkdirSync(segdir, { recursive: true });
    const plan = planSegments(dur, workers);
    await Promise.all(plan.map((p) => runWorker(root, style, fps, p.start, p.secs, segdir, p.idx)));
    // concat only after proving every segment exists
    const segs = listSegments(segdir);
    const v = validateSegments(segs, plan);
    if (!v.ok) {
      clean(segdir, out);
      return { ok: false, truncated: true, error: `missing segments: ${v.missing.join(",")}`, expected: v.expected, got: v.count, dur, fps, workers };
    }
    const list = `${segdir}/concat.txt`;
    fs.writeFileSync(list, segs.map((s) => `file ${segdir}/${s}`).join("\n") + "\n");
    wroteOut = true;
    execFileSync(process.env.FFMPEG || "ffmpeg", ["-y","-v","error","-f","concat","-safe","0","-i",list,"-c","copy",out],{stdio:"inherit"});
    const outDur = probeDur(out);
    if (!durationOk(dur, outDur, fps, plan.length)) {
      clean(segdir, out);
      return { ok: false, truncated: true, error: `assembled ${outDur}s != requested ${dur}s`, outDur, dur, fps, workers, segments: v.count };
    }
    const bytes = fs.statSync(out).size;
    clean(segdir);
    return { ok: true, out, bytes, dur: outDur, requestedDur: dur, fps, workers, segments: v.count };
  } catch (e) {
    // A failed render must not leave a partial clip for the next reader; a
    // pre-existing out this request never touched is left alone.
    if (wroteOut) clean(segdir, out);
    throw e;
  } finally {
    try { fs.rmSync(segdir, { recursive: true, force: true }); } catch {}
  }
}

export function health() {
  const checks = { worker: fs.existsSync(WORKER), segdirWritable: false, ffmpeg: false, ffprobe: false };
  try { fs.accessSync("/tmp", fs.constants.W_OK); checks.segdirWritable = true; } catch {}
  for (const bin of ["ffmpeg", "ffprobe"]) {
    try { execFileSync(process.env[bin.toUpperCase()] || bin, ["-version"], { stdio: "ignore" }); checks[bin] = true; } catch {}
  }
  return { ok: checks.worker && checks.segdirWritable && checks.ffmpeg && checks.ffprobe, checks, active, outputs: inFlightOut.size };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const srv = http.createServer((req, res) => {
    if (req.method === "GET" && req.url.startsWith("/_health")) {
      const h = health();
      res.writeHead(h.ok ? 200 : 503); return res.end(JSON.stringify(h));
    }
    if (req.method === "POST" && req.url.startsWith("/v1/render-page")) {
      if (!TOKEN) {
        res.writeHead(503, { "content-type": "application/json" });
        return res.end(JSON.stringify({ ok: false, error: "render auth not configured (set RENDER_PAGE_TOKEN)" }));
      }
      if (!authorized(req.headers)) {
        res.writeHead(401, { "content-type": "application/json", "www-authenticate": "Bearer" });
        return res.end(JSON.stringify({ ok: false, error: "unauthorized" }));
      }
      let body = "";
      let overflow = false;
      req.on("data", (c) => {
        if (overflow) return;
        body += c;
        if (Buffer.byteLength(body) > MAX_BODY_BYTES) {
          overflow = true;
          res.writeHead(413, { "content-type": "application/json" });
          res.end(JSON.stringify({ ok: false, error: `body exceeds ${MAX_BODY_BYTES} bytes` }));
          req.destroy();
        }
      });
      req.on("end", async () => {
        if (overflow) return;
        let claim;
        try {
          const parsed = JSON.parse(body || "{}");
          if (parsed.out) {
            const resolvedOut = resolvePaths(parsed).out;
            // A second concurrent writer would silently clobber this file.
            if (inFlightOut.has(resolvedOut)) {
              res.writeHead(409, { "content-type": "application/json" });
              return res.end(JSON.stringify({ ok: false, error: "output_in_use", out: resolvedOut }));
            }
            inFlightOut.set(resolvedOut, true);
            claim = resolvedOut;
          }
          active++;
          let r;
          try { r = await render(parsed); } finally { active--; if (claim) inFlightOut.delete(claim); }
          res.writeHead(r.ok ? 200 : 500, { "content-type": "application/json" }); res.end(JSON.stringify(r));
        } catch (e) {
          if (claim) inFlightOut.delete(claim);
          const status = Number.isInteger(e.status) && e.status >= 400 && e.status < 600 ? e.status : 500;
          res.writeHead(status, { "content-type": "application/json" }); res.end(JSON.stringify({ ok: false, error: String(e).slice(0, 400) }));
        }
      });
      return;
    }
    res.writeHead(404); res.end("nf");
  });
  srv.listen(PORT, BIND, () => console.log(`render-page capability on ${BIND}:${PORT}`));
}
