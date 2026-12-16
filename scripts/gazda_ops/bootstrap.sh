#!/bin/bash
# Prepare an isolated Python 3.12 environment. No system package changes, no polling.
set -euo pipefail
umask 022
base=/opt/codrut-gazda
source_root=$(cd -- "$(dirname -- "$0")/../.." && pwd -P)
cd "$source_root"
[[ "$EUID" == 0 && "$(uname -m)" == x86_64 ]]
[[ "$(python3 -c 'import sys; print(sys.version_info[:2])')" == "(3, 12)" ]]
sha256sum --quiet -c SHA256SUMS
[[ $(df --output=avail -k /opt | tail -1) -gt 1572864 ]]
command -v node > /dev/null
test -x /opt/codrut-seo/bin/codex
test -s /etc/codrut-seo/chat.env
test -s /etc/codrut-seo/notify.env
test -s /etc/codrut-seo/telegram.token
test -s /etc/codrut-seo/github.token
test -s /var/lib/codrut-author/.codex-gazda/auth.json
install -d -m 755 "$base" "$base/releases"
exec 8>"$base/activate.lock"
flock -n 8
id -u codrut-notify >/dev/null
id -u codrut-author >/dev/null
getent group codrut-facts >/dev/null || groupadd --system codrut-facts
id -u codrut-publisher >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin codrut-publisher
version=$(sha256sum SHA256SUMS | cut -c1-16)
dest="$base/releases/$version"
if [[ ! -e "$dest" ]]; then
 stage=$(mktemp -d "$base/releases/preparing.XXXXXXXX")
 chmod 755 "$stage"
 while read -r hash path; do
  [[ "$path" == scripts/* || "$path" == img/* ]]
  [[ "$path" != *..* && ! -L "$path" ]]
  install -D -m 644 "$path" "$stage/$path"
 done < SHA256SUMS
 install -m 644 SHA256SUMS "$stage/SHA256SUMS"
 (cd "$stage" && sha256sum --quiet -c SHA256SUMS)
 mv -T "$stage" "$dest"
fi
(cd "$dest" && sha256sum --quiet -c SHA256SUMS)
if [[ ! -e "$base/env" || -f "$base/.installing" ]]; then
  # The Azure image lacks ensurepip. Use a pinned wheel to install only hash-locked binary wheels.
  [[ ! -e "$base/current" ]]
  touch "$base/.installing"
  python3 -m venv --without-pip "$base/env"
  cd "$base"
  curl -fsSL --retry 2 --max-time 60 'https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl' -o pip.whl
  echo '5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb  pip.whl' | sha256sum --check
  PYTHONPATH="$base/pip.whl" env/bin/python -B -m pip install --no-cache-dir --disable-pip-version-check \
    --no-deps --only-binary=:all: --require-hashes -r "$dest/scripts/gazda_ops/requirements-linux.lock"
  ln -sfnT "$(env/bin/python -B -c 'import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())')" env/bin/ffmpeg
  url='https://huggingface.co/rhasspy/piper-voices/resolve/58a8b9408e89ae616f72cdef2df05ebce43aa58d/ro/ro_RO/mihai/medium'
  for name in ro_RO-mihai-medium.onnx ro_RO-mihai-medium.onnx.json; do
    curl -fsSL --retry 2 --max-time 150 "$url/$name" -o "env/$name"
  done
  sha256sum "$dest/scripts/gazda_ops/requirements-linux.lock" | cut -d' ' -f1 > env/requirements.sha256
fi
cd "$base"
test "$(sha256sum "$dest/scripts/gazda_ops/requirements-linux.lock" | cut -d' ' -f1)" = "$(cat env/requirements.sha256)"
echo 'ac9e1be65c059279c53500f11e8c276657c7e48a2d33b733add35dbe75748e29  env/ro_RO-mihai-medium.onnx' | sha256sum -c
echo '676076b40563fd494fca394265b0a90f9a984f2949b89ed3c83447917b3e8f3a  env/ro_RO-mihai-medium.onnx.json' | sha256sum -c
env/bin/ffmpeg -encoders 2>/dev/null | grep 'libopus'
PYTHONPATH="$base/pip.whl" env/bin/python -B -m pip --disable-pip-version-check check
runuser -u codrut-notify -- env PYTHONPATH="$dest/scripts" "$base/env/bin/python" -B -c \
  'import gazda.service, gazda.worker, gazda.seeds, sys; from pathlib import Path; assert len(list(gazda.seeds.load(Path(sys.argv[1]))))==4' "$dest/img"
if [[ -f "$base/.installing" ]]; then unlink "$base/.installing"; fi
echo "Prepared $dest"
