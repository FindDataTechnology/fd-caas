#!/usr/bin/env node
// 渲染链探针（change harden-render-plane-ops）。
// 在渲染容器内运行（`docker exec -i vaas-render node - < probe.mjs`），只打 localhost:8099。
// 判据：doctor.Disk / Chrome / engine 版本三项必须 ok + 一次极小真实出片产出非空字节。
// 退出码四态：0 ok / 1 degraded(doctor:*) / 2 unreachable / 3 render-failed。
// 归因写 stderr（一行），供读者/告警分类。
//
// 测试钩子（不依赖真渲染面，纯判据自证）：
//   PROBE_HEALTHZ_FIXTURE=<json>  用给定 healthz 替代真实读取
//   PROBE_SKIP_RENDER=1           跳过真实出片（配 fixture 用）
//   PROBE_RENDER_FIXTURE=empty|http500  模拟出片失败
const BASE = process.env.PROBE_RENDER_URL || "http://localhost:8099";
const TOKEN = process.env.VAAS_RENDER_TOKEN || ""; // 渲染面要求共享 token（commit ded0b74）
const GATE = ["Disk", "Chrome", "Version"]; // 必须 ok 的自检项（可选出片特性不在此列）

function die(code, reason) { process.stderr.write(reason + "\n"); process.exit(code); }

async function getHealthz() {
  if (process.env.PROBE_HEALTHZ_FIXTURE) {
    try { return JSON.parse(process.env.PROBE_HEALTHZ_FIXTURE); }
    catch (e) { die(2, "unreachable bad fixture: " + e.message); }
  }
  let r;
  try { r = await fetch(BASE + "/healthz", { signal: AbortSignal.timeout(8000) }); }
  catch (e) { die(2, "unreachable healthz: " + (e && e.message || e)); }
  if (!r.ok) die(2, "unreachable healthz HTTP " + r.status);
  try { return await r.json(); } catch (e) { die(2, "unreachable healthz unparsable: " + e.message); }
}

async function tinyRender() {
  if (process.env.PROBE_RENDER_FIXTURE === "empty") die(3, "render-failed empty(fixture)");
  if (process.env.PROBE_RENDER_FIXTURE === "http500") die(3, "render-failed HTTP 500(fixture)");
  const html = '<!doctype html><div data-composition-id="main" data-start="0" data-duration="0.2" '
    + 'data-width="64" data-height="64" data-fps="5">'
    + '<div class="clip" data-start="0" data-duration="0.2" data-track-index="0" '
    + 'style="position:absolute;inset:0;background:#000"></div></div>';
  let r;
  try {
    r = await fetch(BASE + "/v1/render", {
      method: "POST",
      headers: { "content-type": "application/json", ...(TOKEN ? { authorization: "Bearer " + TOKEN } : {}) },
      body: JSON.stringify({ job_id: "probe-" + Date.now(), fps: 5, format: "mp4",
        composition: { html, assets: [] } }),
      signal: AbortSignal.timeout(60000),
    });
  } catch (e) { die(3, "render-failed: " + (e && e.message || e)); }
  if (!r.ok) die(3, "render-failed HTTP " + r.status);
  const buf = Buffer.from(await r.arrayBuffer());
  if (buf.length === 0) die(3, "render-failed empty bytes");
  return buf.length;
}

(async () => {
  const h = await getHealthz();
  const checks = (h && h.doctor && h.doctor.checks) || [];
  for (const c of checks) {
    if (GATE.includes(c.name) && c.ok === false) {
      die(1, "doctor:" + c.name.toLowerCase() + " " + (c.detail || ""));
    }
  }
  if (!h || !h.engine) die(1, "doctor:engine missing");
  let bytes = 0;
  if (process.env.PROBE_SKIP_RENDER !== "1") bytes = await tinyRender();
  process.stderr.write("ok " + h.engine + " doctor=" + GATE.join("/") + " render_bytes=" + bytes + "\n");
  process.exit(0);
})();
