#!/usr/bin/env node
// 渲染资产 GC pin 硬化自证：
//   1) 多实例各写自己的 pin 文件，GC 读并集，两个实例各 pin 的资产都保留；
//   2) pin 落盘失败时留 .pinned.untrusted 哨兵，GC 拒删（fail-safe）；
//   3) TOCTOU：候选确定后、unlink 前新到的 pin 能救回资产；
//   4) 并发删除导致 statSync 抛错时跳过该项、继续扫描；
//   5) 超龄 .tmp/.part 残留回收，新鲜的不动；
//   6) TTL env=0 时 GC 与 server 同口径（都按 1h 下限）。
//   node render-plane/test/gc-pin-hardening.mjs
//   RED: RENDER_PLANE_SERVER=/path/to/old/server.mjs GC_ASSETS=/path/to/old/gc.mjs node test/gc-pin-hardening.mjs
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SELF = fileURLToPath(import.meta.url);
const SERVER = process.env.RENDER_PLANE_SERVER || path.join(HERE, "..", "server.mjs");
const GC = process.env.GC_ASSETS || path.join(HERE, "..", "deploy", "gc-assets.mjs");
const sha = (s) => crypto.createHash("sha256").update(s).digest("hex");
const OLD = (Date.now() - 2 * 3600_000) / 1000;

let fail = 0;
function check(name, cond, detail = "") {
  if (cond) console.log(`ok   ${name}`);
  else { console.error(`FAIL ${name} ${detail}`); fail++; }
}
function tmp() { return fs.mkdtempSync(path.join(os.tmpdir(), "rp-gc-hard-")); }

// ── 子进程模式：在一个独立 server 实例里做 pin 动作 ─────────────────────────
async function child() {
  const mode = process.env.GC_CHILD_MODE;
  const wd = process.env.GC_CHILD_WD;
  const assets = path.join(wd, "assets");
  fs.mkdirSync(assets, { recursive: true });
  // 拦截 pin 落盘：在目标 pin 文件路径放一个目录，使 rename 失败。
  if (mode === "fail") fs.mkdirSync(path.join(assets, `.pinned.${process.pid}`));
  const mod = await import(pathToFileURL(process.env.GC_CHILD_SRV).href);
  mod.markAssetRef(process.env.GC_CHILD_SHA);
  const files = fs.readdirSync(assets).filter((n) => n.startsWith(".pinned"));
  console.log(JSON.stringify({ pid: process.pid, files }));
}

// ── 主测试 ──────────────────────────────────────────────────────────────────
async function main() {
  const { runGc } = await import(pathToFileURL(GC).href);

  // 1) 多实例：两个实例各 pin 一个资产，GC 并集保留两者
  {
    const wd = tmp();
    const assets = path.join(wd, "assets");
    fs.mkdirSync(assets, { recursive: true });
    const a = sha("inst-a"), b = sha("inst-b");
    for (const [id, s] of [["A", a], ["B", b]]) {
      const r = spawnSync(process.execPath, [SELF], {
        env: { ...process.env, GC_CHILD_MODE: "pin", GC_CHILD_WD: wd, GC_CHILD_SRV: SERVER,
          GC_CHILD_SHA: s, VAAS_RENDER_INSTANCE_ID: id, VAAS_RENDER_WORKDIR: wd },
        encoding: "utf8",
      });
      if (r.status !== 0) { console.error(r.stderr); }
    }
    for (const s of [a, b]) {
      const p = path.join(assets, s);
      fs.writeFileSync(p, "x");
      fs.utimesSync(p, OLD, OLD);
    }
    const out = runGc({ dir: assets, ttlH: 1, tmpTtlH: 1 });
    check("two instances: both pinned assets kept", fs.existsSync(path.join(assets, a)) && fs.existsSync(path.join(assets, b)) && out.keptPinned === 2, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 2) pin 落盘失败 → 哨兵 → GC 拒删
  {
    const wd = tmp();
    const assets = path.join(wd, "assets");
    fs.mkdirSync(assets, { recursive: true });
    const a = sha("persist-fail");
    const r = spawnSync(process.execPath, [SELF], {
      env: { ...process.env, GC_CHILD_MODE: "fail", GC_CHILD_WD: wd, GC_CHILD_SRV: SERVER,
        GC_CHILD_SHA: a, VAAS_RENDER_WORKDIR: wd },
      encoding: "utf8",
    });
    let info = {};
    try { info = JSON.parse(r.stdout.trim()); } catch { /* 见 stderr */ }
    check("persist failure leaves untrusted sentinel", info.files?.includes(".pinned.untrusted"), JSON.stringify(info) + r.stderr);
    const p = path.join(assets, a);
    fs.writeFileSync(p, "x");
    fs.utimesSync(p, OLD, OLD);
    const out = runGc({ dir: assets, ttlH: 1, tmpTtlH: 1 });
    check("untrusted pin state refuses deletion", fs.existsSync(p) && out.ok === false && out.removed === 0, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 3) TOCTOU：unlink 前新 pin 救回
  {
    const wd = tmp();
    const a = sha("toctou");
    const p = path.join(wd, a);
    fs.writeFileSync(p, "x");
    fs.utimesSync(p, OLD, OLD);
    fs.writeFileSync(path.join(wd, ".pinned.base"), "");
    const out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1, beforeUnlink: () => {
      fs.writeFileSync(path.join(wd, ".pinned.race"), a);
    } });
    check("pin arriving before unlink rescues asset", fs.existsSync(p) && out.removed === 0, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 4) 并发删除：悬空符号链接让 statSync 抛错，GC 跳到下一项
  {
    const wd = tmp();
    const bad = sha("gone"), good = sha("real");
    fs.symlinkSync(path.join(wd, "nonexistent"), path.join(wd, bad));
    const gp = path.join(wd, good);
    fs.writeFileSync(gp, "x");
    fs.utimesSync(gp, OLD, OLD);
    fs.writeFileSync(path.join(wd, ".pinned.base"), "");
    let out;
    try { out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1 }); } catch (err) {
      out = { ok: false, reason: `threw ${err.message}` };
    }
    check("stat error skips entry and keeps scanning", (() => { try { fs.lstatSync(path.join(wd, bad)); return true; } catch { return false; } })() && !fs.existsSync(gp) && out.ok === true && out.removed === 1 && out.skipped === 1, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 5) .tmp/.part 残留：超龄回收、新鲜保留
  {
    const wd = tmp();
    const oldTmp = `${sha("t1")}.123.abcd.tmp`;
    const oldPart = `${sha("t2")}.123.abcd.part`;
    const freshTmp = `${sha("t3")}.123.abcd.tmp`;
    for (const n of [oldTmp, oldPart]) { fs.writeFileSync(path.join(wd, n), "x"); fs.utimesSync(path.join(wd, n), OLD, OLD); }
    fs.writeFileSync(path.join(wd, freshTmp), "x");
    fs.writeFileSync(path.join(wd, ".pinned.base"), "");
    const out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1 });
    check("over-age tmp/part reclaimed, fresh kept", !fs.existsSync(path.join(wd, oldTmp)) && !fs.existsSync(path.join(wd, oldPart)) && fs.existsSync(path.join(wd, freshTmp)) && out.tempRemoved === 2, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 6) TTL env=0：GC 与 server 都取 1h 下限（0 不能被当成 168）
  {
    const wd = tmp();
    const a = sha("ttl-zero");
    fs.writeFileSync(path.join(wd, a), "x");
    const old90 = (Date.now() - 90 * 60_000) / 1000;
    fs.utimesSync(path.join(wd, a), old90, old90);
    fs.writeFileSync(path.join(wd, ".pinned.base"), "");
    const r = spawnSync(process.execPath, [GC], {
      env: { ...process.env, VAAS_RENDER_ASSET_DIR: wd, VAAS_RENDER_ASSET_TTL_H: "0" },
      encoding: "utf8",
    });
    const out = JSON.parse(r.stdout.trim() || "{}");
    check("TTL env=0 means 1h in GC (matches server)", !fs.existsSync(path.join(wd, a)) && out.removed === 1, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 7) 陈旧 pin（心跳停更）→ 拒删
  {
    const wd = tmp();
    const a = sha("stale-pin");
    const p = path.join(wd, a);
    fs.writeFileSync(p, "x");
    fs.utimesSync(p, OLD, OLD);
    const pin = path.join(wd, ".pinned.stale");
    fs.writeFileSync(pin, "");
    fs.utimesSync(pin, OLD, OLD); // 2h 未更新，超过 3×5min 心跳
    const out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1 });
    check("stale pin state refuses deletion", fs.existsSync(p) && out.ok === false && out.removed === 0, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
  console.log("\nall gc pin hardening checks passed");
}

if (process.env.GC_CHILD_MODE) await child();
else await main();
