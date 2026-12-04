#!/usr/bin/env node
// Two concurrent POSTs for the same job_id/content must render ONCE: the
// queued duplicate reuses the first request's cached result.
//
//   node render-plane/test/same-job-dedupe.mjs
//   RED: RENDER_PLANE_SERVER=/path/to/old/server.mjs node test/same-job-dedupe.mjs
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import net from "node:net";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = process.env.RENDER_PLANE_SERVER || path.join(HERE, "..", "server.mjs");
const TOKEN = "same-job-token";
const payload = Buffer.alloc(600, 0x41);
const shaOf = (b) => crypto.createHash("sha256").update(b).digest("hex");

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

const workdir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-dedupe-"));
const port = await freePort();
const child = spawn(process.execPath, [SERVER], {
  env: {
    ...process.env,
    VAAS_RENDER_PORT: String(port),
    VAAS_RENDER_BIND: "127.0.0.1",
    VAAS_RENDER_WORKDIR: workdir,
    VAAS_RENDER_TOKEN: TOKEN,
    VAAS_RENDER_RATE_PER_MIN: "1000",
    VAAS_RENDER_MAX_CONCURRENCY: "1",
    VAAS_RENDER_QUEUE_MAX: "4",
    VAAS_RENDER_BIN: path.join(HERE, "fake-engine.mjs"),
    FAKE_ENGINE_MS: "900",
  },
  stdio: ["ignore", "pipe", "pipe"],
});
await new Promise((resolve, reject) => {
  const t = setTimeout(() => reject(new Error("server did not start")), 10000);
  child.stdout.on("data", (d) => {
    if (String(d).includes("listening on")) { clearTimeout(t); resolve(); }
  });
  child.stderr.on("data", (d) => process.stderr.write(d));
  child.on("exit", (c) => reject(new Error(`server exited ${c}`)));
});

const body = JSON.stringify({
  job_id: "same-job",
  fps: 10, quality: "draft", format: "mp4",
  composition: {
    html: '<div data-composition-id="main" data-start="0" data-duration="1">dedupe</div>',
    assets: [{ sha256: shaOf(payload), name: "a.png", path: "a.png" }],
  },
});
const render = () => fetch(`http://127.0.0.1:${port}/v1/render`, {
  method: "POST",
  headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
  body,
});

try {
  const put = await fetch(`http://127.0.0.1:${port}/v1/assets/${shaOf(payload)}`, {
    method: "PUT",
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/octet-stream" },
    body: payload,
  });
  check("asset uploaded", put.status === 201, `got ${put.status}`);

  const [a, b] = await Promise.all([render(), render()]);
  check("both requests succeed", a.status === 200 && b.status === 200,
        `got ${a.status}/${b.status}`);
  // The duplicate is answered from the first render's cache; a server without
  // in-flight dedupe re-renders, so both would report a cache miss.
  const caches = [a.headers.get("x-cache"), b.headers.get("x-cache")];
  check("duplicate served from cache (one render)",
        caches.filter((c) => c === "hit").length === 1, `x-cache=${caches}`);
} finally {
  child.kill("SIGKILL");
  fs.rmSync(workdir, { recursive: true, force: true });
}

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall same-job dedupe checks passed");
