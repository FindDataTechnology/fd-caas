#!/usr/bin/env node
// 引用感知的资产 GC：删超过 TTL 且未被任何作业引用的资产。
// 引用表（含入队 pin）在 server 进程内存里，由 server 落 <assets>/.pinned。
// 读不到 pin 清单时一律不删——宁可不回收，也不删正在被作业引用的资产。
import fs from 'node:fs';
import path from 'node:path';

const dir =
  process.env.VAAS_RENDER_ASSET_DIR ||
  path.join(process.env.VAAS_RENDER_WORKDIR || '/tmp/vaas-render', 'assets');
const ttlH = Math.max(1, Number.parseInt(process.env.VAAS_RENDER_ASSET_TTL_H || '168', 10) || 168);

let pins;
try {
  pins = new Set(fs.readFileSync(path.join(dir, '.pinned'), 'utf8').split('\n').filter(Boolean));
} catch {
  console.log(JSON.stringify({ ok: false, reason: 'no-pin-state', removed: 0 }));
  process.exit(0);
}

const cutoff = Date.now() - ttlH * 3600_000;
let removed = 0, keptPinned = 0, keptFresh = 0, bytes = 0, count = 0;
for (const name of fs.readdirSync(dir)) {
  if (!/^[0-9a-f]{64}$/.test(name)) continue;
  const p = path.join(dir, name);
  const st = fs.statSync(p);
  if (pins.has(name)) { keptPinned++; bytes += st.size; count++; continue; }
  if (st.mtimeMs >= cutoff) { keptFresh++; bytes += st.size; count++; continue; }
  try { fs.unlinkSync(p); removed++; } catch { /* 并发已删 */ }
}
console.log(JSON.stringify({ ok: true, removed, keptPinned, keptFresh, count, bytes }));
