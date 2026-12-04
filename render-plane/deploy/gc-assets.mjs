#!/usr/bin/env node
// 引用感知的资产 GC：删超过 TTL 且未被任何作业引用的资产。
// 引用表（含入队 pin）在 server 进程内存里，由每个 server 实例落 <assets>/.pinned.<instanceId>，
// GC 读所有这些文件的并集。读不到/不可信 pin 状态时一律不删——宁可不回收，也不删正在被
// 作业引用的资产。
//
//   node gc-assets.mjs
// 环境变量：VAAS_RENDER_ASSET_DIR / VAAS_RENDER_WORKDIR / VAAS_RENDER_ASSET_TTL_H，
//           VAAS_RENDER_TMP_TTL_H（中断上传的 .tmp/.part 残留，默认 24h）。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SHA_RE = /^[0-9a-f]{64}$/;
const PIN_RE = /^\.pinned(\.|$)/;
const UNTRUSTED_RE = /^\.untrusted(\.|$)/;
// server 每隔心跳周期重写 pin（即使引用未变），GC 据此判断清单是否陈旧。
const HEARTBEAT_S = Math.max(1, intEnv('VAAS_RENDER_PIN_HEARTBEAT_S', 300));
const STALE_MS = HEARTBEAT_S * 3 * 1000;
// server 上传临时文件：<sha>.<pid>.<hex>.tmp；容忍 .part 变体。
const TMP_RE = /^[0-9a-f]{64}\.\d+\.[0-9a-f]+\.(?:tmp|part)$/;

function intEnv(name, dflt) {
  const n = Number.parseInt(process.env[name], 10);
  return Number.isFinite(n) ? n : dflt;
}

function parseHbMs(text) {
  const m = /(?:^|\s)#?hb_ms=(\d+)/.exec(text || '');
  const n = m ? Number.parseInt(m[1], 10) : 0;
  return Number.isFinite(n) ? n : 0;
}

// 返回 { trusted, pins }。trusted=false 表示 pin 状态缺失/损坏/陈旧/被标记不可信。
function readPins(dir, now) {
  let all;
  try {
    all = fs.readdirSync(dir);
  } catch {
    return { trusted: false, pins: new Set() };
  }
  // 新鲜哨兵 = 某实例写失败；陈旧哨兵由死实例遗留，清掉以自愈。
  for (const n of all) {
    if (!UNTRUSTED_RE.test(n)) continue;
    const p = path.join(dir, n);
    let text = '';
    try { text = fs.readFileSync(p, 'utf8'); } catch { return { trusted: false, pins: new Set() }; }
    if (!isStale(p, now, parseHbMs(text))) return { trusted: false, pins: new Set() };
    try { fs.unlinkSync(p); } catch { /* 并发 */ }
  }
  // 新鲜 .pinned*.tmp = 实例正在写，并集不完整，本轮不删；陈旧的视为崩溃残留。
  let hasMidWrite = false;
  for (const n of all) {
    if (!(PIN_RE.test(n) && n.endsWith('.tmp'))) continue;
    if (!isStale(path.join(dir, n), now)) hasMidWrite = true;
  }
  if (hasMidWrite) return { trusted: false, pins: new Set() };
  // 陈旧的 per-instance pin 文件是死实例（pid 复用/崩溃）遗留：本轮忽略，扫描结束后清理。
  // 先不删是为了让 unlink 前的复检看到同样的「明确陈旧」状态，不会因文件消失而误判为无 pin。
  const pins = new Set();
  let live = 0, droppedStale = 0;
  for (const n of all) {
    if (!(PIN_RE.test(n) && !n.endsWith('.tmp'))) continue;
    const p = path.join(dir, n);
    let text;
    try { text = fs.readFileSync(p, 'utf8'); } catch { return { trusted: false, pins: new Set() }; }
    if (isStale(p, now, parseHbMs(text))) { droppedStale += 1; continue; }
    live += 1;
    for (const line of text.split('\n')) {
      const s = line.trim();
      if (SHA_RE.test(s)) pins.add(s);
    }
  }
  // 全部 pin 文件都明确过期 = 死实例遗留，允许继续删（不能因 live=0 永久 fail-safe）；
  // 一个 pin 文件都没有 = 从未见过引用状态，保守拒删。
  if (live === 0) return { trusted: droppedStale > 0, pins };
  return { trusted: true, pins };
}

function isStale(p, now, hbMs = 0) {
  try {
    return now - fs.statSync(p).mtimeMs > Math.max(STALE_MS, hbMs * 3);
  } catch { return false; } // 读不到就不当作陈旧，保守拒删
}

// 扫描结束后清理明确陈旧的 pin/哨兵/写临时文件（死实例自愈）。
function cleanupStale(dir, now) {
  let all;
  try { all = fs.readdirSync(dir); } catch { return; }
  for (const n of all) {
    if (!(PIN_RE.test(n) || UNTRUSTED_RE.test(n))) continue;
    const p = path.join(dir, n);
    let hb = 0;
    try { hb = parseHbMs(fs.readFileSync(p, 'utf8')); } catch { /* tmp/目录 */ }
    if (isStale(p, now, hb)) { try { fs.unlinkSync(p); } catch { /* 并发/目录 */ } }
  }
}

// beforeUnlink 是测试缝：它在每个候选 unlink 前被调用，用来制造 pin 竞态。
export function runGc({ dir, ttlH, tmpTtlH, beforeUnlink } = {}) {
  dir = dir || process.env.VAAS_RENDER_ASSET_DIR || path.join(process.env.VAAS_RENDER_WORKDIR || '/tmp/vaas-render', 'assets');
  ttlH = ttlH ?? Math.max(1, intEnv('VAAS_RENDER_ASSET_TTL_H', 168));
  tmpTtlH = tmpTtlH ?? Math.max(1, intEnv('VAAS_RENDER_TMP_TTL_H', 24));

  const now = Date.now();
  const cutoff = now - ttlH * 3600_000;
  const tmpCutoff = now - tmpTtlH * 3600_000;

  let removed = 0, keptPinned = 0, keptFresh = 0, tempRemoved = 0, skipped = 0, bytes = 0, count = 0;
  let names;
  try {
    names = fs.readdirSync(dir);
  } catch {
    return { ok: false, reason: 'readdir-failed', removed: 0, tempRemoved: 0 };
  }

  // 先回收中断上传的临时残留：它们不是资产，不受 pin 保护。宽松 TTL 防止误删慢速上传。
  for (const name of names) {
    if (!TMP_RE.test(name)) continue;
    const p = path.join(dir, name);
    let st;
    try { st = fs.statSync(p); } catch { skipped++; continue; } // 并发删除
    if (st.mtimeMs >= tmpCutoff) continue;
    try { fs.unlinkSync(p); tempRemoved++; } catch { /* 并发已删 */ }
  }

  const state = readPins(dir, now);
  if (!state.trusted) {
    cleanupStale(dir, now);
    return { ok: false, reason: 'no-trustworthy-pin-state', removed: 0, tempRemoved };
  }

  for (const name of names) {
    if (!SHA_RE.test(name)) continue;
    const p = path.join(dir, name);
    let st;
    try { st = fs.statSync(p); } catch { skipped++; continue; } // 并发删除，跳过继续
    if (state.pins.has(name)) { keptPinned++; bytes += st.size; count++; continue; }
    if (st.mtimeMs >= cutoff) { keptFresh++; bytes += st.size; count++; continue; }
    // TOCTOU：候选确定后、unlink 前再读一次 pin，期间新入队的引用必须救回该资产。
    beforeUnlink?.(name, p);
    const fresh = readPins(dir, now);
    if (!fresh.trusted || fresh.pins.has(name)) { keptPinned++; bytes += st.size; count++; continue; }
    try { fs.unlinkSync(p); removed++; } catch { /* 并发已删 */ }
  }
  cleanupStale(dir, now);
  return { ok: true, removed, keptPinned, keptFresh, tempRemoved, skipped, count, bytes };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  console.log(JSON.stringify(runGc()));
}
