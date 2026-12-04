#!/usr/bin/env node
// render-page self-test — the truncation contract, no browser needed.
//
//   node render-page/test/selftest.mjs
//
// Red arm reproduces the shipped defect: segments named by their float START
// (seg-27.75.mp4 …) are dropped by the int regex, leaving only seg-0000.mp4 —
// yet the old server returned ok:true. Green arm asserts the index-named set is
// fully collected and a fragment is rejected.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { planSegments, listSegments, validateSegments, durationOk, clean } from "../server.mjs";

let fail = 0;
function check(name, cond, detail = "") {
  if (cond) { console.log(`ok   ${name}`); }
  else { console.error(`FAIL ${name} ${detail}`); fail++; }
}

// --- segmentation plan: dur=111, workers=4 ---
const plan = planSegments(111, 4);
check("plan has 4 segments", plan.length === 4, JSON.stringify(plan));
check("starts are 0/27.75/55.5/83.25", JSON.stringify(plan.map((p) => p.start)) === JSON.stringify([0, 27.75, 55.5, 83.25]));
const total = plan.reduce((a, p) => a + p.secs, 0);
check("plan covers the full duration", Math.abs(total - 111) < 1e-6, `total=${total}`);

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "rp-test-"));
try {
  // --- RED ARM: old float naming (what render-seg.mjs used to emit) ---
  for (const s of ["0000", "27.75", "55.5", "83.25"]) fs.writeFileSync(path.join(dir, `seg-${s}.mp4`), "");
  const redSegs = listSegments(dir);
  check("float-named segments are NOT collected (old defect)", redSegs.length === 1, JSON.stringify(redSegs));
  const red = validateSegments(redSegs, plan);
  check("old naming is detected as truncated", red.ok === false && JSON.stringify(red.missing) === JSON.stringify([1, 2, 3]), JSON.stringify(red));

  // --- GREEN ARM: index naming, all four present ---
  fs.rmSync(dir, { recursive: true, force: true }); fs.mkdirSync(dir);
  for (const p of plan) fs.writeFileSync(path.join(dir, `seg-${String(p.idx).padStart(4, "0")}.mp4`), "");
  const greenSegs = listSegments(dir);
  const green = validateSegments(greenSegs, plan);
  check("index-named segments all collected", greenSegs.length === 4 && green.ok === true, JSON.stringify(green));

  // --- missing one segment is detected, never concatenated into a fragment ---
  fs.rmSync(path.join(dir, "seg-0002.mp4"));
  const miss = validateSegments(listSegments(dir), plan);
  check("a missing segment is flagged truncated", miss.ok === false && JSON.stringify(miss.missing) === JSON.stringify([2]), JSON.stringify(miss));
} finally {
  fs.rmSync(dir, { recursive: true, force: true });
}

// --- output duration gate ---
check("full-duration output passes", durationOk(111, 111.05, 12, 4) === true);
check("1/4-duration fragment fails", durationOk(111, 27.75, 12, 4) === false);
check("unprobeable output fails", durationOk(111, NaN, 12, 4) === false);

// --- truncated product is deleted, not left to ship ---
const d2 = fs.mkdtempSync(path.join(os.tmpdir(), "rp-clean-"));
const frag = path.join(d2, "frag.mp4"); fs.writeFileSync(frag, "x");
clean(d2, frag);
check("truncated output removed", !fs.existsSync(frag) && !fs.existsSync(d2));

if (fail) { console.error(`\n${fail} check(s) failed`); process.exit(1); }
console.log("\nall render-page checks passed");
