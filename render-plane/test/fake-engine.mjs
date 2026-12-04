#!/usr/bin/env node
// Fake engine for queue-pin tests: handles --version / doctor --json so the
// server starts, then writes the requested artifact after a short delay.
import fs from "node:fs";

const args = process.argv.slice(2);
if (args.includes("--version")) { console.log("9.9.9"); process.exit(0); }
if (args[0] === "doctor") {
  console.log(JSON.stringify({ ok: true, checks: [
    { name: "Chrome", ok: true, detail: "env: /fake/chrome" },
    { name: "FFmpeg", ok: true, detail: "ok" },
  ] }));
  process.exit(0);
}
const o = args.indexOf("-o");
const out = o >= 0 ? args[o + 1] : null;
await new Promise((r) => setTimeout(r, Number(process.env.FAKE_ENGINE_MS || 1500)));
if (out) fs.writeFileSync(out, "fake-artifact");
process.exit(0);
