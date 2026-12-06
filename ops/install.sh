#!/bin/bash
# Install only this service from an exact reviewed checkout, with a built UI.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'root required'; exit 1; }
source_root=$(cd "$(dirname "$0")/.." && pwd)
sha=${1:?exact source SHA required}
[[ $sha =~ ^[0-9a-f]{40}$ && $(cat "$source_root/SOURCE_SHA") == "$sha" ]] || exit 2
[[ -f "$source_root/frontend/dist/index.html" ]] || exit 3
root=/opt/agent-consilium
release=$root/releases/$sha
[[ ! -e $release ]] || { echo 'release already exists; inspect before retry'; exit 4; }
getent group consilium-egress >/dev/null || groupadd --system consilium-egress
for name in consilium consilium-codex consilium-claude consilium-egress; do
  getent group "$name" >/dev/null || groupadd --system "$name"
  id "$name" >/dev/null 2>&1 || useradd --system -g "$name" --create-home --home-dir "/var/lib/$name" --shell /usr/sbin/nologin "$name"
done
# Only the dedicated workers may reach the constrained egress socket.
usermod -a -G consilium-egress consilium-codex
usermod -a -G consilium-egress consilium-claude
install -d -m 700 -o consilium -g consilium /var/lib/agent-consilium
install -d -m 700 -o consilium-codex -g consilium-codex /var/lib/consilium-codex
install -d -m 700 -o consilium-claude -g consilium-claude /var/lib/consilium-claude
install -d -m 700 -o consilium-codex -g consilium-codex /var/lib/consilium-codex/.codex
install -d -m 700 -o consilium-claude -g consilium-claude /var/lib/consilium-claude/.claude
install -d -m 755 "$root" "$root/releases" "$root/vendor" "$release"
cp -a "$source_root"/. "$release"/
python3 -m venv "$release/venv"
"$release/venv/bin/pip" -q install --require-hashes -r "$release/ops/requirements.txt"
chown -R root:root "$release"
chmod -R u=rwX,go=rX "$release"
# Existing CLI is used as an executable only. Existing credentials are never mounted/copied.
if [[ -x /opt/synoptic-codex/0.171.0/bin/codex && ! -e $root/vendor/codex ]]; then
  ln -s /opt/synoptic-codex/0.171.0/bin/codex "$root/vendor/codex"
fi
install -d -m 700 /var/backups/agent-consilium
if [[ ! -e /var/backups/agent-consilium/encryption.key ]]; then
  umask 077; openssl rand -hex 32 > /var/backups/agent-consilium/encryption.key
fi
previous=
if [[ -L $root/current && -e $root/current ]]; then
  previous=$(readlink -e "$root/current")
fi
# An interrupted bootstrap with no journal is not a working rollback release.
if [[ -n $previous && ! -f /var/lib/agent-consilium/runs.sqlite ]] && ! systemctl is-active --quiet agent-consilium.service; then
  ln -sfn "$previous" "$root/failed-bootstrap"
  previous=
fi
# Validated backup precedes changing any installed working version.
if [[ -n $previous && -f /var/lib/agent-consilium/runs.sqlite ]]; then
  "$previous/venv/bin/python" "$previous/ops/backup.py" /var/lib/agent-consilium/runs.sqlite /var/backups/agent-consilium
fi
install -m 644 "$release/ops/agent-consilium.service" /etc/systemd/system/
install -m 644 "$release/ops/consilium-egress.service" /etc/systemd/system/
for author in codex claude; do
  sed "s/@AUTHOR@/$author/g" "$release/ops/consilium-worker.socket.in" > "/etc/systemd/system/consilium-$author.socket"
  sed "s/@AUTHOR@/$author/g" "$release/ops/consilium-worker@.service.in" > "/etc/systemd/system/consilium-$author@.service"
done
if [[ -n $previous ]]; then
  ln -sfn "$previous" "$root/rollback"
elif [[ -L $root/rollback ]]; then
  mv -T "$root/rollback" "$root/failed-rollback-$sha"
fi
ln -s "$release" "$root/candidate"
mv -Tf "$root/candidate" "$root/current"
systemctl daemon-reload
systemctl enable --now consilium-egress.service
systemctl enable consilium-codex.socket consilium-claude.socket agent-consilium.service
systemctl restart consilium-codex.socket consilium-claude.socket agent-consilium.service consilium-egress.service
for i in {1..20}; do
  if curl --silent --fail --unix-socket /run/agent-consilium/api.sock http://localhost/health; then
    if systemctl is-active --quiet agent-consilium.service consilium-egress.service consilium-codex.socket consilium-claude.socket; then
      printf '\ninstalled=%s previous=%s\n' "$sha" "$previous"; exit 0
    fi
  fi
  sleep 1
done
if [[ -n $previous ]]; then
  ln -s "$previous" "$root/revert"; mv -Tf "$root/revert" "$root/current"
  systemctl restart agent-consilium.service consilium-egress.service consilium-codex.socket consilium-claude.socket
  curl --fail --unix-socket /run/agent-consilium/api.sock http://localhost/health
else
  systemctl stop consilium-codex.socket consilium-claude.socket agent-consilium.service consilium-egress.service
fi
exit 5
