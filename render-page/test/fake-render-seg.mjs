// Test double for render-seg.mjs: no browser, one segment file. The segment
// content records START/SECS so the test can prove each request's own timeline.
import fs from "node:fs";

const start = Number(process.env.START || 0);
const secs = Number(process.env.SECS || 0);
const idx = Number(process.env.SEGIDX || 0);
if (process.argv[2] === "boom") process.exit(1);
await new Promise((r) => setTimeout(r, 120));
fs.writeFileSync(`${process.env.SEGDIR}/seg-${String(idx).padStart(4, "0")}.mp4`, JSON.stringify({ start, secs }));
