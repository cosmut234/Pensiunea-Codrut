#!/bin/bash
# Run only with explicit approval. The previous installation is stopped, never overwritten.
set -euo pipefail
umask 077
base=/opt/codrut-gazda
release=$(cd -- "$(dirname -- "$0")/../.." && pwd -P)
cd "$release"
[[ "$EUID" == 0 && "$release" == "$base"/releases/* && "$#" == 1 && "$1" == --activate ]]
[[ "$release" == "$base/releases/$(sha256sum SHA256SUMS | cut -c1-16)" ]]
sha256sum --quiet -c SHA256SUMS
test -s /var/lib/codrut-author/.codex-gazda/auth.json
exec 8>"$base/activate.lock"
flock -n 8
for job in codrut-seo.service codrut-trends.service 'codrut-analysis@*.service' 'codrut-gazda-site@*.service'; do
  if systemctl is-active --quiet "$job"; then echo "Busy $job"; exit 1; fi
done
facts=/opt/codrut-seo/app/facts
file=$facts/pensiune_facts.json
[[ -d "$facts" && ! -L "$facts" && -f "$file" && ! -L "$file" ]]
backup=$(mktemp -d "$base/before.XXXXXXXX")
echo "Rollback source $backup"
stat -c '%u %g %a' "$facts" >"$backup/directory.mode"
stat -c '%u %g %a' "$file" >"$backup/file.mode"
cp -p "$file" "$backup/facts.json"
if [[ -L "$base/current" ]]; then readlink -f "$base/current" >"$backup/previous"; fi
for unit in codrut-notify.service codrut-chat.socket codrut-gazda.service; do
  if systemctl is-active --quiet "$unit"; then touch "$backup/$unit.active"; fi
  if systemctl is-enabled --quiet "$unit" 2>/dev/null; then touch "$backup/$unit.enabled"; fi
done
for name in codrut-seo.service codrut-analysis@.service codrut-trends.service codrut-trends.timer; do
  existing="/etc/systemd/system/$name.d/90-gazda-account.conf"
  if [[ -f "$existing" ]]; then cp -p "$existing" "$backup/$name.conf"; fi
done
trap 'rc=$?; trap - ERR; bash "$release/scripts/gazda_ops/rollback.sh" "$backup"; exit "$rc"' ERR
if [[ -f "$backup/codrut-gazda.service.active" ]]; then systemctl stop codrut-gazda.service; fi
systemctl disable --now codrut-notify.service codrut-chat.socket
if [[ -d /var/lib/codrut-notify ]]; then cp -a /var/lib/codrut-notify "$backup/legacy"; fi
if [[ -f /var/lib/codrut-gazda/gazda.sqlite ]]; then
  cp -a /var/lib/codrut-gazda "$backup/state"
fi
systemctl stop codrut-gazda-ai.socket codrut-gazda-site.socket 2>/dev/null || true
# Commercial data can only be written by the publication worker.
usermod -aG codrut-facts codrut-seo
chown codrut-publisher:codrut-facts "$facts" "$file"
chmod 2750 "$facts"
chmod 0640 "$file"
runuser -u codrut-seo -- test -r "$file"
ln -sfnT "$release" "$base/current"
for unit in scripts/gazda_ops/*.socket scripts/gazda_ops/*.service; do
  install -m 644 "$unit" /etc/systemd/system/
done
# Keep the host's service accounts, credentials and timer enablement intact.
# The warmer has no access to the author profile or the GitHub token.
for name in codrut-seo.service codrut-analysis@.service codrut-trends.service codrut-trends.timer; do
  folder="/etc/systemd/system/$name.d"
  install -d -m 755 "$folder"
  {
    if [[ "$name" == codrut-trends.* ]]; then
      echo '[Unit]'
      grep '^Description=' "scripts/vps/$name"
    fi
    if [[ "$name" == codrut-trends.timer ]]; then
      # Clear the inherited daily schedule before declaring the replacement.
      printf '[Timer]\nOnCalendar=\n'
      grep '^OnCalendar=' "scripts/vps/$name"
    else
      echo '[Service]'
      for script in collect_data.py check_weekly.py serp_trends.py; do
        printf 'BindReadOnlyPaths=%s/current/scripts/%s:/opt/codrut-seo/app/scripts/%s\n' "$base" "$script" "$script"
      done
      printf 'BindReadOnlyPaths=%s/current/scripts/vps/editorial.py:/opt/codrut-seo/app/scripts/editorial.py\n' "$base"
      if [[ "$name" != codrut-trends.service ]]; then
        echo 'Environment=CODEX_HOME=/var/lib/codrut-author/.codex-gazda'
        printf 'Environment=CODRUT_VERIFIERS=%s/current/scripts\n' "$base"
        printf 'BindReadOnlyPaths=%s/current/scripts/vps/SKILL.md:/opt/codrut-seo/app/data/SKILL.md\n' "$base"
        if [[ "$name" == codrut-seo.service ]]; then echo 'TimeoutStartSec=65min'; fi
        for script in weekly.sh verify.sh; do
          printf 'BindReadOnlyPaths=%s/current/scripts/vps/%s:/opt/codrut-seo/app/scripts/%s\n' "$base" "$script" "$script"
        done
      fi
    fi
  } >"$folder/90-gazda-account.conf"
  chmod 644 "$folder/90-gazda-account.conf"
done
systemctl daemon-reload
systemd-analyze verify /etc/systemd/system/codrut-gazda*.{socket,service} codrut-trends.service codrut-trends.timer
systemctl enable --now codrut-gazda.service
sleep 5
systemctl is-active --quiet codrut-gazda.service
test "$(systemctl show -p NRestarts --value codrut-gazda.service)" = 0
for unit in codrut-gazda-ai.socket codrut-gazda-site.socket codrut-analysis.socket; do
  systemctl is-active --quiet "$unit"
done
if systemctl is-active --quiet codrut-notify.service; then false; fi
systemctl try-restart codrut-trends.timer
trap - ERR
echo "Activated $release"
