#!/usr/bin/env node
// render-plane asset quota / TTL / reference protection.
//
//   node render-plane/test/asset-quota.mjs
//   RED proof: RENDER_PLANE_SERVER=/path/to/old/server.mjs node test/asset-quota.mjs
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import net from "node:net";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = process.env.RENDER_PLANE_SERVER || path.join(HERE, "..", "server.mjs");
const TOKEN = "quota-token";
const tent = (n) => Buffer.alloc(n, 0x41 + (n % 20));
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

// --- unit arm (new server only): refs survive eviction, TTL sweep works ---
if (!process.env.RENDER_PLANE_SERVER) {
  const wd = fs.mkdtempSync(path.join(os.tmpdir(), "rp-quota-unit-"));
  const assets = path.join(wd, "assets");
  fs.mkdirSync(assets, { recursive: true });
  process.env.VAAS_RENDER_WORKDIR = wd;
  process.env.VAAS_RENDER_ASSET_QUOTA_BYTES = "2000";
  process.env.VAAS_RENDER_ASSET_TTL_H = "1";
  const mod = await import(pathToFileURL(SERVER).href);
  try {
    const a = tent(800), b = tent(900);
    const pa = path.join(assets, shaOf(a));
    const pb = path.join(assets, shaOf(b));
    fs.writeFileSync(pa, a); fs.writeFileSync(pb, b);
    mod.markAssetRef(shaOf(a));
    const ev = mod.evictAssets(1000);
    check("referenced asset survives eviction", fs.existsSync(pa), `${pa} removed`);
    check("unreferenced oldest asset evicted to fit quota", !fs.existsSync(pb) && ev.ok, JSON.stringify(ev));
    mod.releaseAssetRef(shaOf(a));

    const stale = path.join(assets, shaOf(tent(50)));
    fs.writeFileSync(stale, tent(50));
    const old = (Date.now() - 2 * 3600_000) / 1000;
    fs.utimesSync(stale, old, old);
    const swept = mod.sweepAssets();
    check("expired unreferenced asset swept", swept === 1 && !fs.existsSync(stale), `swept=${swept}`);
  } finally {
    fs.rmSync(wd, { recursive: true, force: true });
  }
}

// --- black-box arm: quota rejects/evicts on upload; startup sweeps TTL ---
const workdir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-quota-scan-"));
fs.mkdirSync(path.join(workdir, "assets"), { recursive: true });
const staleBytes = tent(77);
const staleSha = shaOf(staleBytes);
fs.writeFileSync(path.join(workdir, "assets", staleSha), staleBytes);
const twoHoursAgo = (Date.now() - 2 * 3600_000) / 1000;
fs.utimesSync(path.join(workdir, "assets", staleSha), twoHoursAgo, twoHoursAgo);

// reuse the pre-seeded workdir for the black-box server
const port = await freePort();
const child = spawn(process.execPath, [SERVER], {
  env: {
    ...process.env,
    VAAS_RENDER_PORT: String(port),
    VAAS_RENDER_BIND: "127.0.0.1",
    VAAS_RENDER_WORKDIR: workdir,
    VAAS_RENDER_TOKEN: TOKEN,
    VAAS_RENDER_ASSET_QUOTA_BYTES: "2000",
    VAAS_RENDER_ASSET_TTL_H: "1",
    VAAS_RENDER_RATE_PER_MIN: "1000",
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

async function put(body) {
  const r = await fetch(`http://127.0.0.1:${port}/v1/assets/${shaOf(body)}`, {
    method: "PUT",
    headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/octet-stream" },
    body,
  });
  return r.status;
}

try {
  check("expired asset removed on startup", !fs.existsSync(path.join(workdir, "assets", staleSha)));

  const a = tent(1000), b = tent(1001);
  check("first 1000B asset accepted", (await put(a)) === 201);
  await new Promise((r) => setTimeout(r, 15));
  check("second 1000B asset accepted", (await put(b)) === 201);
  const c = tent(1002);
  check("asset over quota evicts older unreferenced one", (await put(c)) === 201);
  const onDisk = fs.readdirSync(path.join(workdir, "assets")).filter((n) => /^[0-9a-f]{64}$/.test(n));
  const total = onDisk.reduce((s, n) => s + fs.statSync(path.join(workdir, "assets", n)).size, 0);
  check("asset dir stays within quota", total <= 2000, `total=${total}`);
  check("oldest unreferenced asset was evicted", !fs.existsSync(path.join(workdir, "assets", shaOf(a))));
  const huge = tent(3000);
  check("single asset larger than quota is refused (507)", (await put(huge)) === 507);
} finally {
  child.kill("SIGKILL");
  fs.rmSync(workdir, { recursive: true, force: true });
}

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall render-plane asset quota checks passed");
