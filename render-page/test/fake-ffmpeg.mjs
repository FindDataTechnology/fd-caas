#!/usr/bin/env node
// Test double for ffmpeg: concat the segment files named in the -i list.
import fs from "node:fs";

const args = process.argv.slice(2);
if (args[0] === "-version") process.exit(0);
const list = args[args.indexOf("-i") + 1];
const out = args[args.length - 1];
const files = fs.readFileSync(list, "utf8").trim().split("\n").map((l) => l.replace(/^file /, ""));
fs.writeFileSync(out, files.map((f) => fs.readFileSync(f, "utf8")).join("\n"));
// Simulate an ffmpeg that fails after touching the destination.
if (out.includes("ff-fail")) process.exit(1);
