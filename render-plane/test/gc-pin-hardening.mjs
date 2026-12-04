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
  // 拦截 pin 落盘：在写临时文件路径放一个目录，使 writeFileSync/rename 失败。
  if (mode === "fail") {
    const id = process.env.VAAS_RENDER_INSTANCE_ID || process.pid;
    fs.mkdirSync(path.join(assets, `.pinned.${id}.tmp`));
  }
  const mod = await import(pathToFileURL(process.env.GC_CHILD_SRV).href);
  if (mode === "fail-reset") {
    const id = process.env.VAAS_RENDER_INSTANCE_ID;
    const block = path.join(assets, `.pinned.${id}.tmp`);
    fs.mkdirSync(block);
    mod.markAssetRef(process.env.GC_CHILD_SHA); // 失败
    const failedCount = mod.pinPersistFailureCount();
    fs.rmdirSync(block);
    mod.markAssetRef(sha("reset-second")); // 成功
    console.log(JSON.stringify({
      failedCount, okCount: mod.pinPersistFailureCount(),
      sentinel: fs.existsSync(path.join(assets, `.untrusted.${id}`)),
    }));
    return;
  }
  mod.markAssetRef(process.env.GC_CHILD_SHA);
  const files = fs.readdirSync(assets).filter((n) => n.startsWith(".pinned") || n.startsWith(".untrusted"));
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
        GC_CHILD_SHA: a, VAAS_RENDER_INSTANCE_ID: "FAIL", VAAS_RENDER_WORKDIR: wd },
      encoding: "utf8",
    });
    let info = {};
    try { info = JSON.parse(r.stdout.trim()); } catch { /* 见 stderr */ }
    check("persist failure leaves own untrusted sentinel", info.files?.some((f) => f.startsWith(".untrusted.")), JSON.stringify(info) + r.stderr);
    const p = path.join(assets, a);
    fs.writeFileSync(p, "x");
    fs.utimesSync(p, OLD, OLD);
    const out = runGc({ dir: assets, ttlH: 1, tmpTtlH: 1 });
    check("untrusted pin state refuses deletion", fs.existsSync(p) && out.ok === false && out.removed === 0, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 2b) 哨兵按实例：A 写失败，B 成功不能擦 A 的哨兵；A 的旧 pin 文件保留
  {
    const wd = tmp();
    const assets = path.join(wd, "assets");
    fs.mkdirSync(assets, { recursive: true });
    const a1 = sha("A-old"), b = sha("B-ok");
    const child = (mode, id, s) => spawnSync(process.execPath, [SELF], {
      env: { ...process.env, GC_CHILD_MODE: mode, GC_CHILD_WD: wd, GC_CHILD_SRV: SERVER,
        GC_CHILD_SHA: s, VAAS_RENDER_INSTANCE_ID: id, VAAS_RENDER_WORKDIR: wd },
      encoding: "utf8",
    });
    child("pin", "A", a1);
    child("fail", "A", sha("A-new")); // A 后续写失败
    child("pin", "B", b);             // B 成功
    const sentinelA = path.join(assets, ".untrusted.A");
    const oldPin = path.join(assets, ".pinned.A");
    check("instance B success does not clear instance A sentinel",
      fs.existsSync(sentinelA) && !fs.existsSync(path.join(assets, ".untrusted.B")), fs.readdirSync(assets).join(","));
    const oldPinText = fs.existsSync(oldPin) ? fs.readFileSync(oldPin, "utf8") : "";
    check("failed instance keeps its previous pin file", oldPinText.includes(a1));
    check("any fresh instance sentinel refuses deletion", (() => {
      const p = path.join(assets, sha("victim"));
      fs.writeFileSync(p, "x"); fs.utimesSync(p, OLD, OLD);
      const out = runGc({ dir: assets, ttlH: 1, tmpTtlH: 1 });
      return fs.existsSync(p) && out.ok === false;
    })());
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 2c) persist_failures：失败累加、成功后复位且清掉自己的哨兵
  {
    const wd = tmp();
    fs.mkdirSync(path.join(wd, "assets"), { recursive: true });
    const r = spawnSync(process.execPath, [SELF], {
      env: { ...process.env, GC_CHILD_MODE: "fail-reset", GC_CHILD_WD: wd, GC_CHILD_SRV: SERVER,
        GC_CHILD_SHA: sha("reset-first"), VAAS_RENDER_INSTANCE_ID: "RESET", VAAS_RENDER_WORKDIR: wd },
      encoding: "utf8",
    });
    let info = {};
    try { info = JSON.parse(r.stdout.trim()); } catch { /* 见 stderr */ }
    check("persist_failures increments then resets on success", info.failedCount === 1 && info.okCount === 0 && info.sentinel === false, JSON.stringify(info) + r.stderr);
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

  // 6b) 崩溃遗留的 .pinned*.tmp 过期后自愈清掉，GC 恢复工作
  {
    const wd = tmp();
    const a = sha("after-crash");
    fs.writeFileSync(path.join(wd, a), "x");
    fs.utimesSync(path.join(wd, a), OLD, OLD);
    fs.writeFileSync(path.join(wd, ".pinned.live"), "");
    const crashTmp = path.join(wd, ".pinned.dead.tmp");
    fs.writeFileSync(crashTmp, "");
    fs.utimesSync(crashTmp, OLD, OLD);
    const out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1 });
    check("stale pin tmp self-heals and GC resumes", !fs.existsSync(crashTmp) && !fs.existsSync(path.join(wd, a)) && out.ok === true && out.removed === 1, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 6c) 只有死实例 pin（无活实例）时，过期文件剔除后允许删除资产
  {
    const wd = tmp();
    const a = sha("dead-instance");
    fs.writeFileSync(path.join(wd, a), "x");
    fs.utimesSync(path.join(wd, a), OLD, OLD);
    const dead = path.join(wd, ".pinned.999999");
    fs.writeFileSync(dead, a);
    fs.utimesSync(dead, OLD, OLD);
    const out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1 });
    check("stale dead-instance pin dropped, asset reclaimed", !fs.existsSync(dead) && !fs.existsSync(path.join(wd, a)) && out.ok === true && out.removed === 1, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 6d) server/GC 心跳 env 不一致：pin 文件自带 hb_ms 时按文件声明判陈旧，不误删活实例 pin
  {
    const wd = tmp();
    const a = sha("hb-mismatch");
    fs.writeFileSync(path.join(wd, a), "x");
    fs.utimesSync(path.join(wd, a), OLD, OLD);
    const pin = path.join(wd, ".pinned.server");
    fs.writeFileSync(pin, `#hb_ms=${3600_000}\n${a}\n`);
    const halfHour = (Date.now() - 30 * 60_000) / 1000;
    fs.utimesSync(pin, halfHour, halfHour); // 比 GC env 的 15 分钟旧，但远小于 server 声明的 3h
    const out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1 }); // GC env 缺省 300s
    check("pin-declared heartbeat prevents premature stale drop", fs.existsSync(pin) && fs.existsSync(path.join(wd, a)) && out.keptPinned === 1, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  // 7) 死实例遗留的未信任哨兵过期后自愈清掉
  {
    const wd = tmp();
    const a = sha("stale-sentinel");
    const p = path.join(wd, a);
    fs.writeFileSync(p, "x");
    fs.utimesSync(p, OLD, OLD);
    fs.writeFileSync(path.join(wd, ".pinned.live"), "");
    const dead = path.join(wd, ".untrusted.999999");
    fs.writeFileSync(dead, "");
    fs.utimesSync(dead, OLD, OLD); // 2h 未刷新，超过 3×5min 心跳
    const out = runGc({ dir: wd, ttlH: 1, tmpTtlH: 1 });
    check("stale sentinel self-heals, GC resumes", !fs.existsSync(dead) && !fs.existsSync(p) && out.ok === true && out.removed === 1, JSON.stringify(out));
    fs.rmSync(wd, { recursive: true, force: true });
  }

  if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
  console.log("\nall gc pin hardening checks passed");
}

if (process.env.GC_CHILD_MODE) await child();
else await main();
