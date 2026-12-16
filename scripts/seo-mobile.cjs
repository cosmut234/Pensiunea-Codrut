// node scripts/seo-mobile.cjs <public-snapshot> <page.html> [other.html ...]
// stdout is reserved for the complete screenshot manifest.
'use strict';

const { lstatSync, readFileSync } = require('node:fs');
const { createHash } = require('node:crypto');
const { dirname, extname, join, resolve } = require('node:path');

const origin = 'https://codrut.invalid';
const pageName = /^[a-z0-9-]+\.html$/;
const assets = {
  stylesheet: /^(?:site|home|interior|interactions|tarife|vedere)\.css$|^dist\/output\.css$/,
  script: /^site\.js$/,
  image: /^img\/(?:[a-zA-Z0-9_-]+\/)*[a-zA-Z0-9_-]+\.(?:png|jpe?g|webp|avif|svg|gif)$/,
  font: /^fonts\/[a-zA-Z0-9_-]+\.woff2$/,
};
const types = {
  '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript',
  '.woff2': 'font/woff2', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
  '.webp': 'image/webp', '.avif': 'image/avif', '.svg': 'image/svg+xml', '.gif': 'image/gif',
};

// Paths have already passed a type-specific allowlist. Reject links (including
// directory junctions) before reading anything from the isolated snapshot.
function checkDirectory(dir) {
  if (!lstatSync(dir).isDirectory()) throw new Error('Invalid snapshot directory');
}

function publicFile(root, name) {
  const parts = name.split('/');
  const basename = parts.pop();
  let dir = root;
  for (const part of parts) {
    dir = join(dir, part);
    checkDirectory(dir);
  }
  const file = join(dir, basename);
  if (!lstatSync(file).isFile()) throw new Error('Invalid public file: ' + name);
  return file;
}

async function capture(browser, root, name) {
  const html = readFileSync(publicFile(root, name));
  const sha256 = createHash('sha256').update(html).digest('hex');
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 1,
    locale: 'ro-RO', reducedMotion: 'reduce', serviceWorkers: 'block', offline: true,
  });
  try {
    let assetError;
    await context.route('**/*', async route => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname.slice(1);
      const type = request.resourceType();
      if (request.method() !== 'GET' || url.origin !== origin ||
          !(type === 'document' ? path === name : assets[type]?.test(path))) {
        return route.abort();
      }
      let body;
      try {
        body = type === 'document' ? html : readFileSync(publicFile(root, path));
      } catch (error) {
        assetError ??= error;
        return route.abort();
      }
      return route.fulfill({
        body, contentType: types[extname(path)],
        headers: {
          'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'",
          'X-DNS-Prefetch-Control': 'off',
        },
      });
    });

    const page = await context.newPage();
    await page.goto(origin + '/' + name);
    await page.addStyleTag({ content: `
      .cookie-banner, [data-cookie-banner], .mobile-actions, .mobile-menu, dialog {
        display: none !important;
      }
      * { content-visibility: visible !important; transition: none !important; }
    ` });
    await page.evaluate(async () => {
      const images = [...document.images].filter(img => img.src || img.srcset);
      for (const img of images) {
        img.decoding = 'sync';
        img.loading = 'eager';
      }
      await Promise.all(images.map(img => img.decode().catch(() => {
        if (new URL(img.currentSrc || img.src, location.href).origin === location.origin) {
          throw new Error('Could not decode local image');
        }
      })));
      await document.fonts.ready;
      // Give Chromium a paint at each viewport, including off-screen photos
      // with asynchronous decoding, then restore the normal header.
      const paint = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const height = document.documentElement.scrollHeight;
      if (height > 65535) throw new Error('Page too tall for a full-size JPEG');
      for (let y = 0; y < height; y += innerHeight) {
        scrollTo({ top: y, behavior: 'instant' });
        await paint();
      }
      scrollTo({ top: 0, behavior: 'instant' });
      await paint();
    });
    if (assetError) throw assetError;

    // Keep the entire page at native CSS resolution, even for long guides.
    for (const quality of [90, 78, 60, 40]) {
      const jpeg = await page.screenshot({ fullPage: true, animations: 'disabled', type: 'jpeg', quality });
      if (jpeg.length <= 6_000_000) return { sha256, jpeg: jpeg.toString('base64') };
    }
    throw new Error('Screenshot exceeds 6 MB: ' + name);
  } finally {
    await context.close();
  }
}

async function main([directory, ...names]) {
  if (!directory || !names.length || names.some(name => !pageName.test(name))) {
    throw new Error('Usage: node seo-mobile.cjs <public-snapshot> <page.html> [other.html ...]');
  }
  const root = resolve(directory);
  for (let dir = root; dir !== dirname(dir); dir = dirname(dir)) checkDirectory(dir);
  for (const name of names) publicFile(root, name);

  const { chromium } = require('playwright');
  const browser = await chromium.launch({
    channel: process.platform === 'win32' ? 'msedge' : undefined,
    headless: true, args: ['--host-resolver-rules=MAP * ~NOTFOUND'],
  });
  const manifest = {};
  try {
    for (const name of new Set(names)) manifest[name] = await capture(browser, root, name);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify(manifest) + '\n');
}

main(process.argv.slice(2)).catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
