#!/bin/bash
# Run as a separate user in a network namespace with loopback only.
set -euo pipefail
# Only the screenshot manifest can cross back to the editorial process.
exec 3>&1 1>&2
base=/opt/codrut-seo/setup
export PATH="/opt/codrut-seo/bin:$PATH" NODE_PATH="$base/node_modules"
export PLAYWRIGHT_BROWSERS_PATH="$base/browser"
export LD_LIBRARY_PATH="$base/runtime/usr/lib/x86_64-linux-gnu"
export npm_config_offline=true npm_config_ignore_scripts=true
# Run the project's build and browser checks in a disposable copy. No Git or credentials.
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
export FONTCONFIG_FILE="$work/fonts.conf"
printf '<fontconfig><dir>%s/runtime/usr/share/fonts</dir><cachedir>%s</cachedir></fontconfig>\n' "$base" "$work" > "$FONTCONFIG_FILE"
tar -xf - --no-same-owner --no-same-permissions
cmp package.json /opt/codrut-seo/deps/package.json
cmp package-lock.json /opt/codrut-seo/deps/package-lock.json
ln -s "$base/build/node_modules" node_modules
mkdir -p dist
if [[ -n "${CODRUT_VERIFIERS:-}" ]]; then
  # Use a single trusted suite for old and current public snapshots. Only
  # public page content enters this network-isolated working directory.
  npm run build:css
  node "$CODRUT_VERIFIERS/verify-site.mjs" "$work"
  node "$CODRUT_VERIFIERS/verify-analytics.cjs" "$work"
  node "$CODRUT_VERIFIERS/verify-attribution.cjs" "$work"
  if (( $# )); then
    node "$CODRUT_VERIFIERS/seo-mobile.cjs" "$work" "$@" >&3
  else
    echo '{}' >&3
  fi
  exit 0
fi
# The project uses Edge on Windows. The VPS has the Playwright Chromium headless shell.
sed -i "s/channel: 'msedge', //g" scripts/verify-analytics.cjs scripts/verify-attribution.cjs
# Keep checking new pages on older master revisions with a static page list.
if ! grep -q 'readdirSync(root)' scripts/verify-site.mjs; then
  sed -i '1i import { readdirSync } from "node:fs";' scripts/verify-site.mjs
  sed -i '/^const errors =/i for (const f of readdirSync(root)) if (f.endsWith(".html") \&\& !f.startsWith("vedere-") \&\& !pages.includes(f)) pages.push(f);' scripts/verify-site.mjs
fi
npm run build:css
npm test
node scripts/verify-analytics.cjs
node scripts/verify-attribution.cjs
if (( $# )); then
  node "$(dirname "$0")/seo-mobile.cjs" "$work" "$@" >&3
else
  echo '{}' >&3
fi
