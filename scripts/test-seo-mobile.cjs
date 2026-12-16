// node scripts/test-seo-mobile.cjs [public-snapshot]
'use strict';

const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { spawnSync } = require('node:child_process');
const { mkdtempSync, readdirSync, readFileSync, rmdirSync, symlinkSync, unlinkSync } = require('node:fs');
const { tmpdir } = require('node:os');
const { join, resolve } = require('node:path');

const root = resolve(process.argv[2] || join(__dirname, '..'));
const script = join(__dirname, 'seo-mobile.cjs');
function run(...args) {
  const result = spawnSync(process.execPath, [script, ...args], {
    encoding: 'utf8', maxBuffer: 64_000_000, timeout: 120_000,
  });
  if (result.error) throw result.error;
  return result;
}

function reject(...args) {
  const result = run(...args);
  assert.equal(result.status, 1, args.join(' '));
  assert.equal(result.stdout, '');
  assert.ok(result.stderr.trim());
}

reject(root);
for (const name of ['../index.html', '..\\index.html', 'img/../index.html', '%2e%2e%2findex.html',
  'data/private.html', '/index.html', 'index.html?x', 'site.js', 'no-such-page-314159.html']) {
  reject(root, 'index.html', name);
}

// A directory junction exercises Windows link handling without developer mode.
const dir = mkdtempSync(join(tmpdir(), 'seo-mobile-'));
const link = join(dir, 'snapshot');
try {
  symlinkSync(root, link, process.platform === 'win32' ? 'junction' : 'dir');
  try {
    reject(link, 'index.html');
  } finally {
    unlinkSync(link);
  }
} finally {
  rmdirSync(dir);
}

const pages = readdirSync(root).filter(name => name.endsWith('.html'));
const result = run(root, ...pages);
assert.equal(result.status, 0, result.stderr);
const manifest = JSON.parse(result.stdout);
assert.deepEqual(Object.keys(manifest), pages);
for (const name of pages) {
  const { sha256, jpeg } = manifest[name];
  assert.equal(sha256, createHash('sha256').update(readFileSync(join(root, name))).digest('hex'), name);
  const jpg = Buffer.from(jpeg, 'base64');
  assert.equal(jpg.toString('base64'), jpeg, name);
  assert.ok(jpg.length <= 6_000_000, name);
  assert.equal(jpg.readUInt16BE(0), 0xffd8, name);
  assert.equal(jpg.readUInt16BE(jpg.length - 2), 0xffd9, name);
  const frame = jpg.indexOf(Buffer.from([0xff, 0xc0]));
  assert.ok(frame > 0, name);
  assert.equal(jpg.readUInt16BE(frame + 7), 390, name);
  assert.ok(jpg.readUInt16BE(frame + 5) >= 844, name);
  if (name === 'index.html') assert.ok(jpg.readUInt16BE(frame + 5) > 10_000, name);
}
console.log(`Verified ${pages.length} mobile JPEGs and invalid input handling.`);
