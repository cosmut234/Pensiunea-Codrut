// Run from a Git checkout. Gazda also verifies public snapshots without Git.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const git = (args, input) => execFileSync("git", args, { cwd: root, input, encoding: "utf8" }).split("\0").filter(Boolean);
const tracked = git(["ls-files", "-z"]);

test("keep private files, caches and marketing sources out of Git", () => {
  const local = ["dosar-organic/START.md", "image-gen-1.png", "Morning coffee on the terrace.png", "scripts/__pycache__/test.pyc",
    ".venv-check/pyvenv.cfg", "output/playwright/home.png", ".pytest_cache/README.md",
    "data/pensiune_facts.json", "reports/weekly-2000-01-01.md", ".env"];
  const ignored = git(["check-ignore", "--no-index", "-z", "--stdin"], local.join("\0") + "\0");
  assert.deepEqual(local.filter(name => !ignored.includes(name)), []);
  const generated = /^(?:dosar-organic\/|output\/playwright\/|image-gen-\d+\.png$)|(?:^|\/)(?:__pycache__|\.pytest_cache)\/|\.(?:py[co]|orig|rej|bak)$/i;
  assert.deepEqual(tracked.filter(name => generated.test(name)), []);
});

test("public assets resolve and new unused files are reviewed", () => {
  const assets = new Set(tracked.filter(name => /^(?:img|fonts|vendor)\//.test(name)));
  const sources = tracked.filter(name => /^[\w-]+\.(?:html|css|js)$/.test(name) || name === "sitemap.xml");
  const references = new Set();
  for (const name of sources) {
    const source = readFileSync(join(root, name), "utf8");
    for (const [path] of source.matchAll(/\b(?:img|fonts|vendor)\/[\w./-]+\.(?:webp|avif|png|jpe?g|svg|woff2|js)\b/g)) {
      references.add(path);
    }
  }
  // motion.js constructs these names at runtime, and OFL.txt travels with the fonts.
  for (const path of ["vendor/gsap.min.js", "vendor/ScrollTrigger.min.js", "fonts/OFL.txt"]) references.add(path);
  const historical = new Set(["img/liana.png", "img/madalina.webp", "img/miaela.png", "img/moieciu.webp", "img/zona.webp"]);
  assert.deepEqual([...references].filter(name => !assets.has(name) || !existsSync(join(root, name))), [], "Missing tracked assets");
  assert.deepEqual([...assets].filter(name => !references.has(name) && !historical.has(name)), [],
    "Check generated, shared and historical URLs before archiving assets");
});
