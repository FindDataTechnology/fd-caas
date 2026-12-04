#!/usr/bin/env node
// render-page path containment + auth. Red on the pre-fix server (caller
// controlled root/out/style, no token, listen on 0.0.0.0).
//
//   node render-page/test/paths.mjs
//   RED proof: RENDER_PAGE_SERVER=/path/to/old/server.mjs node test/paths.mjs
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = process.env.RENDER_PAGE_SERVER || path.join(HERE, "..", "server.mjs");
const TOKEN = "paths-token";

let fail = 0;
function check(name, cond, detail = "") {
  if (cond) console.log(`ok   ${name}`);
  else { console.error(`FAIL ${name} ${detail}`); fail++; }
}

function freePort() {
  return new Promise((resolve) => {
    const s = net.createServer();
    s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => resolve(p)); });
  });
}

function segdirs() {
  try { return fs.readdirSync("/tmp").filter((n) => n.startsWith("rp-")); } catch { return []; }
}

const rootDir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-root-"));
const outDir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-out-"));
const outsideDir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-outside-"));
const linkDir = path.join(outDir, "link-out");
fs.symlinkSync(outsideDir, linkDir, "dir");
const port = await freePort();
let stdout = "";
const child = spawn(process.execPath, [SERVER], {
  env: {
    ...process.env,
    RENDER_PAGE_PORT: String(port),
    RENDER_PAGE_TOKEN: TOKEN,
    RENDER_PAGE_ROOT_BASE: rootDir,
    RENDER_PAGE_OUT_DIR: outDir,
    LEMO_ROOT: rootDir,
    RENDER_PAGE_WORKER: path.join(HERE, "fake-render-seg.mjs"),
    RENDER_PAGE_MAX_BODY_BYTES: "4096",
    FFMPEG: path.join(HERE, "fake-ffmpeg.mjs"),
    FFPROBE: path.join(HERE, "fake-ffprobe.mjs"),
  },
  stdio: ["ignore", "pipe", "pipe"],
});
await new Promise((resolve, reject) => {
  const t = setTimeout(() => reject(new Error("server did not start")), 8000);
  child.stdout.on("data", (d) => {
    stdout += String(d);
    if (stdout.includes("render-page capability")) { clearTimeout(t); resolve(); }
  });
  child.stderr.on("data", (d) => process.stderr.write(d));
  child.on("exit", (c) => reject(new Error(`server exited ${c}`)));
});

async function post(body, token = TOKEN) {
  const headers = {};
  if (token) headers.authorization = `Bearer ${token}`;
  const r = await fetch(`http://127.0.0.1:${port}/v1/render-page`, {
    method: "POST", headers, body: JSON.stringify(body),
  });
  return { status: r.status, body: await r.json() };
}

const outsideOut = path.join(os.tmpdir(), `rp-escape-${process.pid}-${Date.now()}.mp4`);
const validOut = path.join(outDir, `ok-${process.pid}.mp4`);
try {
  check("binds loopback by default", stdout.includes(`127.0.0.1:${port}`), stdout.trim());

  const noTok = await post({ style: "whiteboard", dur: 1, workers: 1 }, "");
  check("POST without token is 401", noTok.status === 401, `got ${noTok.status}`);

  const esc = await post({ style: "whiteboard", root: rootDir, out: outsideOut, dur: 1, workers: 1 });
  check("out outside allowed dir is 400", esc.status === 400, `got ${esc.status}`);
  check("outside out was not written", !fs.existsSync(outsideOut));

  const badRoot = await post({ style: "whiteboard", root: "/etc", dur: 1, workers: 1 });
  check("root outside allowed base is 400", badRoot.status === 400, `got ${badRoot.status}`);

  const badStyle = await post({ style: "../evil", dur: 1, workers: 1 });
  check("non-whitelisted style is 400", badStyle.status === 400, `got ${badStyle.status}`);

  const symOut = path.join(linkDir, `symlink-escape-${process.pid}.mp4`);
  const sym = await post({ style: "whiteboard", root: rootDir, out: symOut, dur: 1, workers: 1 });
  check("out through a symlinked dir outside the base is 400", sym.status === 400, `got ${sym.status}`);
  check("symlink target was not written", !fs.existsSync(path.join(outsideDir, path.basename(symOut))));

  const big = await fetch(`http://127.0.0.1:${port}/v1/render-page`, {
    method: "POST",
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
    body: JSON.stringify({ style: "whiteboard", pad: "x".repeat(8192) }),
  });
  check("oversized body is 413", big.status === 413, `got ${big.status}`);
  try { await big.arrayBuffer(); } catch { /* connection closed on overflow */ }

  const ok = await post({ style: "whiteboard", root: rootDir, out: validOut, dur: 1, workers: 1 });
  check("valid request succeeds", ok.status === 200 && ok.body.ok === true, JSON.stringify(ok.body));
  check("valid output is the confined path", ok.body.out === validOut, ok.body.out);

  const before = new Set(segdirs());
  const bad = await post({ style: "boom", root: rootDir, dur: 1, workers: 1 });
  check("worker failure is an error, not ok", bad.status === 500, `got ${bad.status}`);
  const leftovers = segdirs().filter((n) => !before.has(n));
  check("failed render leaves no segment dir", leftovers.length === 0, leftovers);
} finally {
  child.kill("SIGKILL");
  for (const f of [outsideOut, validOut]) { try { fs.rmSync(f, { force: true }); } catch {} }
  fs.rmSync(rootDir, { recursive: true, force: true });
  fs.rmSync(outDir, { recursive: true, force: true });
  fs.rmSync(outsideDir, { recursive: true, force: true });
}

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall render-page path/auth checks passed");
