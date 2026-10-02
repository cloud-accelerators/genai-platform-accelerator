#!/usr/bin/env node
// Stamps infra/package.json's version onto every frontend workspace's
// package.json. Frontend apps are private and never published, so they
// don't bump independently — they just track "what's deployed," same as
// the Python Lambdas, which have no version field of their own.
// Wired as infra/package.json's `postversion` script, so it runs
// automatically after `npm version patch/minor/major`.
const fs = require("fs");
const path = require("path");

const repoRoot = path.resolve(__dirname, "..");
const { version } = require(path.join(repoRoot, "infra", "package.json"));

const targets = [
  "frontend/shared/package.json",
  "frontend/hitl-review/package.json",
  "frontend/cfo-dashboard/package.json",
];

for (const relPath of targets) {
  const fullPath = path.join(repoRoot, relPath);
  const pkg = JSON.parse(fs.readFileSync(fullPath, "utf8"));
  if (pkg.version === version) continue;
  pkg.version = version;
  fs.writeFileSync(fullPath, JSON.stringify(pkg, null, 2) + "\n");
  console.log(`synced ${relPath} -> ${version}`);
}
