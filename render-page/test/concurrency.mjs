#!/usr/bin/env node
// render-page concurrency contract, no browser/ffmpeg needed:
//   node render-page/test/concurrency.mjs
//
// Red on the shipped server: two same-style requests both default to
// /tmp/render-page-<style>.mp4, so they overwrite each other and both return
// ok:true. Green: each request gets a unique out, and an explicit shared out is
// rejected with 409 instead of being clobbered.
import { spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = path.join(HERE, "..", "server.mjs");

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

async function startServer() {
  const port = await freePort();
  const child = spawn(process.execPath, [SERVER], {
    env: {
      ...process.env,
      RENDER_PAGE_PORT: String(port),
      RENDER_PAGE_TOKEN: "concurrency-token",
      RENDER_PAGE_OUT_DIR: os.tmpdir(),
      RENDER_PAGE_ROOT_BASE: os.tmpdir(),
      RENDER_PAGE_WORKER: path.join(HERE, "fake-render-seg.mjs"),
      FFMPEG: path.join(HERE, "fake-ffmpeg.mjs"),
      FFPROBE: path.join(HERE, "fake-ffprobe.mjs"),
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  await new Promise((resolve, reject) => {
    const t = setTimeout(() => reject(new Error("server did not start")), 5000);
    child.stdout.on("data", (d) => {
      if (String(d).includes("render-page capability")) { clearTimeout(t); resolve(); }
    });
    child.stderr.on("data", (d) => process.stderr.write(d));
    child.on("exit", (c) => reject(new Error(`server exited ${c}`)));
  });
  return { child, port };
}

async function post(port, body) {
  const r = await fetch(`http://127.0.0.1:${port}/v1/render-page`, { method: "POST", headers: { authorization: "Bearer concurrency-token" }, body: JSON.stringify(body) });
  return { status: r.status, body: await r.json() };
}

const { child, port } = await startServer();
const leftovers = [];
try {
  // --- default out: concurrent same style, different durations ---
  const [a, b] = await Promise.all([
    post(port, { style: "whiteboard", dur: 10, workers: 1 }),
    post(port, { style: "whiteboard", dur: 20, workers: 1 }),
  ]);
  for (const r of [a, b]) if (r.body.out) leftovers.push(r.body.out);
  check("both concurrent default renders succeed", a.status === 200 && b.status === 200, `${a.status}/${b.status}`);
  check("default outputs are unique", a.body.out !== b.body.out, `${a.body.out} vs ${b.body.out}`);
  const readSecs = (p) => { try { return JSON.parse(fs.readFileSync(p, "utf8")).secs; } catch { return null; } };
  check("first output holds its own dur", readSecs(a.body.out) === a.body.dur, `want ${a.body.dur} got ${readSecs(a.body.out)}`);
  check("second output holds its own dur", readSecs(b.body.out) === b.body.dur, `want ${b.body.dur} got ${readSecs(b.body.out)}`);

  // --- explicit shared out: second request is refused, not clobbering ---
  const shared = path.join(os.tmpdir(), `rp-shared-${process.pid}-${Date.now()}.mp4`);
  leftovers.push(shared);
  const [c, d] = await Promise.all([
    post(port, { style: "whiteboard", dur: 10, workers: 1, out: shared }),
    post(port, { style: "whiteboard", dur: 20, workers: 1, out: shared }),
  ]);
  const statuses = [c.status, d.status].sort();
  check("same explicit out: one 200, one 409", statuses[0] === 200 && statuses[1] === 409, statuses.join("/"));
  const conflict = [c, d].find((x) => x.status === 409);
  check("409 names output_in_use", conflict?.body?.error === "output_in_use", JSON.stringify(conflict?.body));
  const winner = [c, d].find((x) => x.status === 200);
  check("winner's file keeps its dur", winner && readSecs(shared) === winner.body.dur, `want ${winner?.body?.dur} got ${readSecs(shared)}`);

  // --- the explicit-out lock is released once the request ends ---
  const again = await post(port, { style: "whiteboard", dur: 5, workers: 1, out: shared });
  check("lock released after request ends", again.status === 200, `${again.status} ${JSON.stringify(again.body)}`);

  // --- a failed render removes its partial output ---
  const failedOut = path.join(os.tmpdir(), `rp-ff-fail-${process.pid}-${Date.now()}.mp4`);
  leftovers.push(failedOut);
  const failed = await post(port, { style: "whiteboard", dur: 5, workers: 1, out: failedOut });
  check("failed render returns 500", failed.status === 500, `${failed.status} ${JSON.stringify(failed.body)}`);
  check("failed render removes partial output", !fs.existsSync(failedOut));

  // --- a render that never touched the out must not delete a pre-existing file ---
  const keepOut = path.join(os.tmpdir(), `rp-keep-${process.pid}-${Date.now()}.mp4`);
  fs.writeFileSync(keepOut, "preexisting");
  leftovers.push(keepOut);
  const kept = await post(port, { style: "boom", dur: 5, workers: 1, out: keepOut });
  check("worker failure returns 500", kept.status === 500, `${kept.status}`);
  check("pre-existing out is left alone", fs.existsSync(keepOut) && fs.readFileSync(keepOut, "utf8") === "preexisting");

  // --- health stays 200 and exposes busy state ---
  const h = await fetch(`http://127.0.0.1:${port}/_health`);
  const hb = await h.json();
  check("health is 200", h.status === 200 && hb.ok === true, JSON.stringify(hb));
  check("health exposes active count", typeof hb.active === "number", JSON.stringify(hb));
  check("health reports idle", hb.active === 0 && hb.outputs === 0, JSON.stringify(hb));
} finally {
  child.kill();
  for (const f of leftovers) { try { fs.rmSync(f, { force: true }); } catch {} }
}

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall render-page concurrency checks passed");
