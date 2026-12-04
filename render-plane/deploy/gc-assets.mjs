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
const PIN_SENTINEL = '.pinned.untrusted';
// server 每隔心跳周期重写 pin（即使引用未变），GC 据此判断清单是否陈旧。
const HEARTBEAT_S = Math.max(1, intEnv('VAAS_RENDER_PIN_HEARTBEAT_S', 300));
// server 上传临时文件：<sha>.<pid>.<hex>.tmp；容忍 .part 变体。
const TMP_RE = /^[0-9a-f]{64}\.\d+\.[0-9a-f]+\.(?:tmp|part)$/;

function intEnv(name, dflt) {
  const n = Number.parseInt(process.env[name], 10);
  return Number.isFinite(n) ? n : dflt;
}

// 返回 { trusted, pins }。trusted=false 表示 pin 状态缺失/损坏/陈旧/被标记不可信。
function readPins(dir, now) {
  let names;
  try {
    names = fs.readdirSync(dir).filter((n) => PIN_RE.test(n) && !n.endsWith('.tmp'));
  } catch {
    return { trusted: false, pins: new Set() };
  }
  // 遗留的写临时文件说明某个实例正在写或写失败，此时并集不完整。
  let hasMidWrite = false;
  try {
    hasMidWrite = fs.readdirSync(dir).some((n) => PIN_RE.test(n) && n.endsWith('.tmp'));
  } catch { /* 读不到按陈旧处理 */ return { trusted: false, pins: new Set() }; }
  if (names.length === 0 || hasMidWrite || names.includes(PIN_SENTINEL)) {
    return { trusted: false, pins: new Set() };
  }
  const pins = new Set();
  let newest = 0;
  try {
    for (const n of names) {
      const p = path.join(dir, n);
      newest = Math.max(newest, fs.statSync(p).mtimeMs);
      for (const line of fs.readFileSync(p, 'utf8').split('\n')) {
        const s = line.trim();
        if (s) pins.add(s);
      }
    }
  } catch {
    return { trusted: false, pins: new Set() };
  }
  // 心跳 3 个周期未更新：实例可能已停写/盘满写不进，清单不可信。
  if (now - newest > HEARTBEAT_S * 3 * 1000) {
    return { trusted: false, pins: new Set() };
  }
  return { trusted: true, pins };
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
  return { ok: true, removed, keptPinned, keptFresh, tempRemoved, skipped, count, bytes };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  console.log(JSON.stringify(runGc()));
}
