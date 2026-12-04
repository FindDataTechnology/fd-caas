#!/usr/bin/env node
// A queued render already owns its assets: quota eviction must not delete a
// sha referenced by a job waiting on the concurrency semaphore.
//
//   node render-plane/test/asset-queue-pin.mjs
//   RED: RENDER_PLANE_SERVER=/path/to/old/server.mjs node test/asset-queue-pin.mjs
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import net from "node:net";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = process.env.RENDER_PLANE_SERVER || path.join(HERE, "..", "server.mjs");
const TOKEN = "queue-pin-token";
const tent = (n) => Buffer.alloc(n, 0x30 + (n % 10));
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

const workdir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-queue-"));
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
    VAAS_RENDER_ASSET_QUOTA_BYTES: "2000",
    VAAS_RENDER_BIN: path.join(HERE, "fake-engine.mjs"),
    FAKE_ENGINE_MS: "1200",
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

async function put(buf) {
  const r = await fetch(`http://127.0.0.1:${port}/v1/assets/${shaOf(buf)}`, {
    method: "PUT",
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/octet-stream" },
    body: buf,
  });
  return r.status;
}
async function render(job, buf) {
  const r = await fetch(`http://127.0.0.1:${port}/v1/render`, {
    method: "POST",
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
    body: JSON.stringify({
      job_id: job, fps: 10, quality: "draft", format: "mp4",
      composition: {
        html: '<div data-composition-id="main" data-start="0" data-duration="1">queue pin test</div>',
        assets: [{ sha256: shaOf(buf), name: "a.png", path: "a.png" }],
      },
    }),
  });
  let body = null;
  try { body = await r.json(); } catch { /* binary on success */ }
  return { status: r.status, body };
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

try {
  const a = tent(800), b = tent(801);
  check("asset A uploaded", (await put(a)) === 201);
  await sleep(20);
  check("asset B uploaded", (await put(b)) === 201);

  const p1 = render("job-active", b); // acquires the single worker
  await sleep(350);
  const p2 = render("job-queued", a); // waits in the queue
  await sleep(350);

  // C would need evicting A to fit; A is owned by the queued job.
  const cStatus = await put(tent(802));
  check("upload needing a queued job's asset is refused", cStatus === 507, `got ${cStatus}`);

  const [r2, r1] = await Promise.all([p2, p1]);
  check("queued render still finds its asset", r2.status === 200, `got ${r2.status} ${JSON.stringify(r2.body)}`);
  check("active render completes", r1.status === 200, `got ${r1.status}`);
} finally {
  child.kill("SIGKILL");
  fs.rmSync(workdir, { recursive: true, force: true });
}

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall queue-pin checks passed");
