#!/usr/bin/env node
// Test double for ffprobe: sum the SECS recorded in the fake concatenated file.
import fs from "node:fs";

const args = process.argv.slice(2);
if (args[0] === "-version") process.exit(0);
const file = args[args.length - 1];
const parts = fs.readFileSync(file, "utf8").trim().split("\n").map((l) => JSON.parse(l));
console.log(parts.reduce((a, p) => a + p.secs, 0));
