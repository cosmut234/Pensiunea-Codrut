#!/bin/bash
# Installed root-owned. Only the fixed account switches and network namespace need privileges.
set -euo pipefail
umask 077
export PATH=/opt/codrut-seo/bin:/usr/local/bin:/usr/sbin:/usr/bin:/bin
export OPENBLAS_NUM_THREADS=1
base=/opt/codrut-seo
app=$base/app/scripts
python=$base/setup/venv/bin/python
cd "$base"
mode=${MODE:-preview}
[[ "$mode" == preview || "$mode" == publish ]]
export MODE="$mode"
# Both units open the same stable inode, even if a runtime directory is removed.
exec 9</var/lib/codrut-seo
if [[ "$mode" == publish ]]; then
  flock -w 1860 9
else
  flock -n 9 || exit 1
fi
[[ $(df --output=avail -k /var/lib | tail -1) -gt 1572864 ]] || { echo "Less than 1.5 GiB free"; exit 1; }

seo() { runuser -u codrut-seo -- "$@"; }
author() { runuser -u codrut-author -- "$@"; }
job() { seo "$python" -B "$app/editorial.py" "$@"; }

job checkout
if [[ ${REUSE_TODAY:-0} != 1 ]]; then
  (
    cd /etc/codrut-seo
    [[ ! -s google.json ]] || GOOGLE_SERVICE_ACCOUNT_JSON=$(cat google.json)
    [[ ! -s gsc.json ]] || GSC_SERVICE_ACCOUNT_JSON=$(cat gsc.json)
    [[ ! -s ga4.json ]] || GA4_SERVICE_ACCOUNT_JSON=$(cat ga4.json)
    [[ ! -s gsc-site ]] || GSC_SITE_URL=$(cat gsc-site)
    [[ ! -s ga4-property ]] || GA4_PROPERTY_ID=$(cat ga4-property)
    export GOOGLE_SERVICE_ACCOUNT_JSON GSC_SERVICE_ACCOUNT_JSON GA4_SERVICE_ACCOUNT_JSON GSC_SITE_URL GA4_PROPERTY_ID
    cd "$base"
    job collect
  )
fi
author codex login status 2>&1 | grep -q 'Logged in using ChatGPT' || {
  echo "Codex ChatGPT login required"; exit 1;
}
echo "Preparing private editorial analysis"
# Only JSON and the trusted skill enter the model. No repository checkout, GitHub token,
# Google key, terminal tools, network tools or browser profile in the editorial workspace.
job packet | author bash -c '
  cd "$HOME"
  exec codex exec --ephemeral --ignore-user-config --ignore-rules --skip-git-repo-check \
    --sandbox read-only --disable shell_tool --disable unified_exec --disable apps \
    -c "web_search=\"disabled\"" -c "model_reasoning_effort=\"medium\"" \
    --output-schema "$1/response.json" -o "$HOME/proposal.json" - \
    > /dev/null 2> "$HOME/last-run.log"
' -- "$app"
author cat /var/lib/codrut-author/proposal.json | job apply
echo "Checking isolated copy without external network access"
pages=$(job pages)
targets=()
if [[ -n "$pages" && "$mode" == publish ]]; then mapfile -t targets <<<"$pages"; fi
seo bash -c 'cd "$HOME/site"; tar -cf - -- *.html *.js *.css *.txt sitemap.xml _redirects img fonts vendor scripts package*.json' |
  unshare -n bash -c 'ip link set lo up; exec runuser -u codrut-check -- bash "$@"' -- "$app/verify.sh" "${targets[@]}" |
  job previews
if [[ "$mode" == publish ]]; then
  job publish < /etc/codrut-seo/github.token
else
  job publish < /dev/null
fi
