#!/usr/bin/env node
// GC 引用感知自证：
//   1) server 把活动引用（含排队 pin）落 <assets>/.pinned；
//   2) 超龄但被引用的资产不删，超龄且无引用才删；
//   3) 读不到 pin 清单时不删（保守）。
//   node render-plane/test/gc-reference-aware.mjs
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = path.join(HERE, "..", "server.mjs");
const GC = path.join(HERE, "..", "deploy", "gc-assets.mjs");
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const OLD = (Date.now() - 2 * 3600_000) / 1000; // TTL=1h 时算超龄

let fail = 0;
function check(name, cond, detail = "") {
  if (cond) console.log(`ok   ${name}`);
  else { console.error(`FAIL ${name} ${detail}`); fail++; }
}

// 1) server 落 pin 清单
const wd = fs.mkdtempSync(path.join(os.tmpdir(), "rp-gc-unit-"));
const assets = path.join(wd, "assets");
fs.mkdirSync(assets, { recursive: true });
process.env.VAAS_RENDER_WORKDIR = wd;
const mod = await import(pathToFileURL(SERVER).href);
try {
  const a = sha("pinned");
  const pinFile = () => path.join(assets, fs.readdirSync(assets).find((n) => /^\.pinned\./.test(n)));
  mod.markAssetRef(a);
  check("markAssetRef persists pin list", fs.readFileSync(pinFile(), "utf8").includes(a));
  mod.releaseAssetRef(a);
  check("releaseAssetRef clears pin list", fs.readFileSync(pinFile(), "utf8").trim().split("\n").every((l) => !l.trim() || l.startsWith("#")));

  const stale = path.join(assets, a);
  fs.writeFileSync(stale, "x");
  fs.utimesSync(stale, OLD, OLD);
  mod.markAssetRef(a);
  check("in-process sweep keeps over-age referenced asset", mod.sweepAssets() === 0 && fs.existsSync(stale));
  mod.releaseAssetRef(a);
} finally {
  fs.rmSync(wd, { recursive: true, force: true });
}

// 2) 独立 GC 进程：超龄被引用保留 / 超龄无引用删除
function runGc(dir) {
  const r = spawnSync(process.execPath, [GC], {
    env: { ...process.env, VAAS_RENDER_ASSET_DIR: dir, VAAS_RENDER_ASSET_TTL_H: "1" },
    encoding: "utf8",
  });
  return { code: r.status, out: JSON.parse(r.stdout.trim() || "{}") };
}
const d2 = fs.mkdtempSync(path.join(os.tmpdir(), "rp-gc-run-"));
try {
  const pinned = sha("keep"), loose = sha("drop");
  for (const s of [pinned, loose]) {
    const p = path.join(d2, s);
    fs.writeFileSync(p, "0123456789");
    fs.utimesSync(p, OLD, OLD);
  }
  fs.writeFileSync(path.join(d2, ".pinned"), `${pinned}\n`);
  const { out } = runGc(d2);
  check("referenced over-age asset kept", fs.existsSync(path.join(d2, pinned)));
  check("unreferenced over-age asset removed", !fs.existsSync(path.join(d2, loose)) && out.removed === 1, JSON.stringify(out));

  fs.rmSync(path.join(d2, ".pinned"));
  const looseOnly = sha("lonely");
  const lp = path.join(d2, looseOnly);
  fs.writeFileSync(lp, "x");
  fs.utimesSync(lp, OLD, OLD);
  const unsafe = runGc(d2);
  check("no pin state -> delete nothing (fail-safe)", fs.existsSync(lp) && unsafe.out.ok === false, JSON.stringify(unsafe.out));
} finally {
  fs.rmSync(d2, { recursive: true, force: true });
}

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall gc reference-aware checks passed");
