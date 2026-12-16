#!/bin/bash
# Keep the latest data intact. Never rewind commercial facts or automatically replay old jobs.
set -euo pipefail
umask 077
base=/opt/codrut-gazda
[[ "$EUID" == 0 && "$#" == 1 ]]
backup=$(realpath -e "$1")
[[ "$backup" =~ ^/opt/codrut-gazda/before\.[[:alnum:]]{8}$ && -f "$backup/directory.mode" && -f "$backup/file.mode" ]]
systemctl disable --now codrut-gazda.service 2>/dev/null || true
systemctl stop codrut-gazda-ai.socket codrut-gazda-site.socket 2>/dev/null || true
if systemctl is-active --quiet 'codrut-gazda-site@*.service'; then
  echo 'Wait for the publication worker and retry rollback.'
  exit 1
fi
facts=/opt/codrut-seo/app/facts
restore_mode() {
  local user group mode
  read -r user group mode <"$1"
  chown "$user:$group" "$2"
  chmod "$mode" "$2"
}
restore_mode "$backup/directory.mode" "$facts"
restore_mode "$backup/file.mode" "$facts/pensiune_facts.json"
for name in codrut-seo.service codrut-analysis@.service codrut-trends.service codrut-trends.timer; do
  target="/etc/systemd/system/$name.d/90-gazda-account.conf"
  if [[ -f "$backup/$name.conf" ]]; then
    install -m 644 "$backup/$name.conf" "$target"
  elif [[ -f "$target" ]]; then
    unlink "$target"
  fi
done
if [[ -s "$backup/previous" ]]; then
  previous=$(cat "$backup/previous")
  [[ "$previous" =~ ^/opt/codrut-gazda/releases/[0-9a-f]{16}$ ]]
  ln -sfnT "$previous" "$base/current"
  for unit in "$previous"/scripts/gazda_ops/*.{socket,service}; do
    install -m 644 "$unit" /etc/systemd/system/
  done
fi
systemctl daemon-reload
systemctl try-restart codrut-trends.timer
for unit in codrut-chat.socket codrut-notify.service codrut-gazda.service; do
  if [[ -e "$backup/$unit.enabled" ]]; then systemctl enable "$unit"; fi
  if [[ -e "$backup/$unit.active" ]]; then systemctl start "$unit"; fi
done
echo 'Previous services restored. Keep the new database for reconciliation.'
