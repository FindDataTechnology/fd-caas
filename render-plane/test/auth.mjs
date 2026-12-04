#!/usr/bin/env node
// render-plane access control: red on the pre-fix server (asset PUT / render /
// debug were open and bind defaulted to 0.0.0.0).
//
//   node render-plane/test/auth.mjs
//
// RED proof: RENDER_PLANE_SERVER=/path/to/old/server.mjs node test/auth.mjs
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import net from "node:net";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = process.env.RENDER_PLANE_SERVER || path.join(HERE, "..", "server.mjs");
const TOKEN = "test-token-" + crypto.randomBytes(4).toString("hex");
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);
const sha = crypto.createHash("sha256").update(PNG).digest("hex");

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

async function startServer(extraEnv = {}) {
  const port = await freePort();
  const workdir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-auth-"));
  const child = spawn(process.execPath, [SERVER], {
    env: {
      ...process.env,
      VAAS_RENDER_PORT: String(port),
      VAAS_RENDER_BIND: "127.0.0.1",
      VAAS_RENDER_WORKDIR: workdir,
      VAAS_RENDER_TOKEN: TOKEN,
      VAAS_RENDER_DEBUG: "1",
      ...extraEnv,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  await new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error("server did not start")), 8000);
    child.stdout.on("data", (d) => {
      if (String(d).includes("listening on")) { clearTimeout(t); resolve(); }
    });
    child.stderr.on("data", (d) => process.stderr.write(d));
    child.on("exit", (c) => reject(new Error(`server exited ${c}`)));
  });
  return { child, port, workdir };
}

async function req(port, method, p, { body, token } = {}) {
  const headers = {};
  if (body !== undefined) headers["content-type"] = "application/octet-stream";
  if (token) headers.authorization = `Bearer ${token}`;
  const r = await fetch(`http://127.0.0.1:${port}${p}`, { method, body, headers });
  let json = null;
  try { json = await r.json(); } catch { /* non-JSON */ }
  return { status: r.status, json };
}

const { child, port, workdir } = await startServer({ VAAS_RENDER_RATE_PER_MIN: "3" });
try {
  // --- unauthenticated: all three write/debug endpoints must be closed ---
  const put = await req(port, "PUT", `/v1/assets/${sha}`, { body: PNG });
  check("asset PUT without token is 401", put.status === 401, `got ${put.status}`);
  const render = await req(port, "POST", "/v1/render", { body: "{}" });
  check("render without token is 401", render.status === 401, `got ${render.status}`);
  const dbg = await req(port, "GET", "/v1/_debug/env");
  check("debug without token is 401", dbg.status === 401, `got ${dbg.status}`);

  // --- valid token works (positive arm) ---
  const okPut = await req(port, "PUT", `/v1/assets/${sha}`, { body: PNG, token: TOKEN });
  check("asset PUT with token succeeds", okPut.status === 201, `got ${okPut.status}`);
  const okDbg = await req(port, "GET", "/v1/_debug/env", { token: TOKEN });
  check("debug with token is reachable", okDbg.status === 200, `got ${okDbg.status}`);
  check("debug does not expose env key names", okDbg.json && !("keys" in okDbg.json) && !("leaked" in okDbg.json), JSON.stringify(okDbg.json));

  // --- per-IP quota: 3/min, the 4th authenticated request is refused ---
  await req(port, "GET", "/v1/_debug/env", { token: TOKEN });
  const over = await req(port, "GET", "/v1/_debug/env", { token: TOKEN });
  check("request over per-IP quota is 429", over.status === 429, `got ${over.status}`);
} finally {
  child.kill("SIGKILL");
  fs.rmSync(workdir, { recursive: true, force: true });
}

// --- fail closed when no token is configured ---
const mis = await startServer({ VAAS_RENDER_TOKEN: "" });
try {
  const r = await req(mis.port, "PUT", `/v1/assets/${sha}`, { body: PNG });
  check("unconfigured token fails closed (503)", r.status === 503, `got ${r.status}`);
  const h = await req(mis.port, "GET", "/healthz");
  check("healthz stays public", h.status === 200, `got ${h.status}`);
} finally {
  mis.child.kill("SIGKILL");
  fs.rmSync(mis.workdir, { recursive: true, force: true });
}

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall render-plane auth checks passed");
