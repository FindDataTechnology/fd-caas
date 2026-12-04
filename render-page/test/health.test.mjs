#!/usr/bin/env node
// render-page /_health 自测：健康检查必须实检 chromium/ffmpeg，缺任一即不 ok。
// 只 import 模块，不真渲染：
//   node test/health.test.mjs

import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { health } from '../server.mjs';

let failures = 0;
function check(name, fn) {
  try { fn(); console.log(`[PASS] ${name}`); }
  catch (e) { failures += 1; console.log(`[FAIL] ${name} — ${e.message}`); }
}

const saved = { ...process.env };

check('ffmpeg 缺失 ⇒ ok:false', () => {
  process.env.FFMPEG = '/nonexistent/ffmpeg';
  const h = health();
  assert.equal(h.checks.ffmpeg, false);
  assert.equal(h.ok, false);
});

check('chromium 缺失 ⇒ ok:false 且 checks.chromium=false', () => {
  delete process.env.FFMPEG;
  process.env.CHROME = '/nonexistent/chromium';
  const h = health();
  assert.equal(h.checks.chromium, false);
  assert.equal(h.ok, false);
});

check('chromium 存在但不可执行（坏 ELF/缺 so）⇒ ok:false', () => {
  delete process.env.FFMPEG;
  const bad = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'bad-chrome-')), 'chromium');
  fs.writeFileSync(bad, 'not a real executable\n');
  fs.chmodSync(bad, 0o755);            // X_OK 会通过，exec 必须失败
  process.env.CHROME = bad;
  const h = health();
  assert.equal(h.checks.chromium, false);
  assert.equal(h.ok, false);
});

check('工具齐备 ⇒ ok:true', () => {
  delete process.env.FFMPEG;
  process.env.CHROME = process.execPath; // 任意可执行文件代表 chromium 存在
  const h = health();
  assert.equal(h.checks.chromium, true, `chromium ${JSON.stringify(h.checks)}`);
  assert.equal(h.ok, true, JSON.stringify(h.checks));
});

process.env = saved;
console.log(`\n${failures === 0 ? 'ALL PASS' : `${failures} FAIL`}`);
process.exit(failures === 0 ? 0 : 1);
