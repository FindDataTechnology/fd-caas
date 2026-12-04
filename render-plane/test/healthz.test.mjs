#!/usr/bin/env node
// healthz 真值自测：用假引擎（可控 version/doctor）证明判据吃到 doctor 与
// Chrome 实检，而不是只看 env 字符串；并证明运行期复检能回绿、无需重启。
// 不依赖真 hyperframes/Chrome，可在任何机器跑：
//   node test/healthz.test.mjs

import fs from 'node:fs';
import fsp from 'node:fs/promises';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = path.resolve(HERE, '..', 'server.mjs');

let failures = 0;
function check(name, cond, detail) {
  const ok = Boolean(cond);
  if (!ok) failures += 1;
  console.log(`[${ok ? 'PASS' : 'FAIL'}] ${name}${detail === undefined ? '' : ` — ${JSON.stringify(detail)}`}`);
}

const freePort = () => new Promise((resolve, reject) => {
  const s = net.createServer();
  s.once('error', reject);
  s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(port)); });
});

const OK_CHECKS = ['Version', 'Node.js', 'FFmpeg', 'FFprobe', 'Chrome', 'Memory', 'Disk']
  .map((name) => ({ name, ok: true, detail: 'fake' }));

async function makeFixture() {
  const dir = await fsp.mkdtemp(path.join(os.tmpdir(), 'rp-healthz-'));
  const bin = path.join(dir, 'fake-hf');
  await fsp.writeFile(bin, `#!/usr/bin/env node
const fs = require('node:fs');
const args = process.argv.slice(2);
if (args[0] === '--version') { console.log('hyperframes 0.10.2'); process.exit(0); }
if (args[0] === 'doctor') {
  const state = JSON.parse(fs.readFileSync(process.env.HYPERFRAMES_FAKE_STATE, 'utf8'));
  if (state.text !== undefined) { console.log(state.text); process.exit(0); }
  console.log(JSON.stringify(state));
  process.exit(0);
}
process.exit(0);
`);
  await fsp.chmod(bin, 0o755);
  const chrome = path.join(dir, 'chromium');
  await fsp.writeFile(chrome, '#!/bin/sh\nexit 0\n');
  await fsp.chmod(chrome, 0o755);
  const state = path.join(dir, 'doctor.json');
  return { dir, bin, chrome, state };
}

async function writeDoctor(statePath, checks = OK_CHECKS, ok = true) {
  await fsp.writeFile(statePath, JSON.stringify({ ok, checks }));
}

async function start(fx, { chrome = fx.chrome } = {}) {
  const port = await freePort();
  const workdir = path.join(fx.dir, `work-${port}`);
  const child = spawn(process.execPath, [SERVER], {
    env: {
      PATH: process.env.PATH,
      VAAS_RENDER_BIN: fx.bin,
      VAAS_RENDER_PORT: String(port),
      VAAS_RENDER_BIND: '127.0.0.1',
      VAAS_RENDER_WORKDIR: workdir,
      VAAS_RENDER_HEALTH_REFRESH_MS: '300',
      HYPERFRAMES_BROWSER_PATH: chrome,
      HYPERFRAMES_FAKE_STATE: fx.state,
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let logs = '';
  child.stdout.on('data', (b) => { logs += b; });
  child.stderr.on('data', (b) => { logs += b; });
  const url = `http://127.0.0.1:${port}/healthz`;
  for (let i = 0; i < 100; i++) {
    try { await fetch(url); return { child, url, logs: () => logs, workdir }; } catch { await new Promise((r) => setTimeout(r, 100)); }
  }
  child.kill('SIGKILL');
  throw new Error(`server did not come up:\n${logs}`);
}

async function stop(server) {
  server.child.kill('SIGTERM');
  await new Promise((r) => { const t = setTimeout(r, 5000); server.child.once('close', () => { clearTimeout(t); r(); }); });
}

async function healthz(url) {
  const res = await fetch(url);
  return { status: res.status, body: await res.json() };
}

async function waitFor(pred, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await healthz(pred.url);
    if (pred(last.body)) return last;
    await new Promise((r) => setTimeout(r, 200));
  }
  return last;
}

const fx = await makeFixture();
const servers = [];
try {
  // 1. 全绿：ok true / HTTP 200
  await writeDoctor(fx.state);
  const healthy = await start(fx);
  servers.push(healthy);
  const h = await healthz(healthy.url);
  check('全绿 ⇒ ok:true 且 HTTP 200', h.body.ok === true && h.status === 200, { status: h.status, failed: h.body.failed });

  // 2. chrome 路径不存在（env 字符串仍 truthy）⇒ ok:false、failed 含 Chrome
  const missing = await start(fx, { chrome: path.join(fx.dir, 'no-such-chromium') });
  servers.push(missing);
  const m = await healthz(missing.url);
  check('chrome 路径不存在 ⇒ ok:false 且 HTTP 503',
    m.body.ok === false && m.status === 503, { status: m.status, failed: m.body.failed });
  check('失败项含 Chrome', (m.body.failed || []).includes('Chrome'), m.body.failed);

  // 3. doctor Disk false ⇒ ok:false（env 与 chrome 都正常也会红）
  await writeDoctor(fx.state, OK_CHECKS.map((c) => c.name === 'Disk' ? { ...c, ok: false } : c), false);
  const diskBad = await start(fx);
  servers.push(diskBad);
  const d = await healthz(diskBad.url);
  check('doctor Disk=false ⇒ ok:false 且 failed 含 Disk',
    d.body.ok === false && (d.body.failed || []).includes('Disk'), { status: d.status, failed: d.body.failed });

  // 4. 运行期坏→好：不重启，healthz 自动回绿
  await writeDoctor(fx.state);
  const recovered = await waitFor(Object.assign((body) => body.ok === true, { url: diskBad.url }));
  check('doctor 恢复 ⇒ 同一进程 healthz 自动回绿', recovered?.body.ok === true,
    { status: recovered?.status, failed: recovered?.body.failed, logs: diskBad.logs().slice(-300) });

  // 5. 旧引擎无 doctor --json（文本 fallback、无 checks）⇒ 不能恒 503
  await fsp.writeFile(fx.state, JSON.stringify({
    text: 'hyperframes doctor\n✓ Version\n✓ Chrome  env: /usr/bin/chromium\n✓ Disk',
  }));
  const oldEngine = await start(fx);
  servers.push(oldEngine);
  const oe = await healthz(oldEngine.url);
  check('旧引擎（无 checks）⇒ 仅 version+chrome 判定，ok:true 且 200',
    oe.body.ok === true && oe.status === 200,
    { status: oe.status, failed: oe.body.failed, doctor: oe.body.doctor });
} finally {
  await Promise.all(servers.map(stop));
  await fsp.rm(fx.dir, { recursive: true, force: true });
}

console.log(`\n${failures === 0 ? 'ALL PASS' : `${failures} FAIL`}`);
process.exit(failures === 0 ? 0 : 1);
