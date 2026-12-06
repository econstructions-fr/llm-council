#!/bin/bash
set -euo pipefail
[[ $EUID -eq 0 ]] || exit 1
root=/opt/agent-consilium
previous=
if [[ -L $root/rollback && -e $root/rollback ]]; then
  previous=$(readlink -e "$root/rollback")
fi
if [[ -z $previous ]]; then
  # First installation: return to the prior absence of this service, retain all data.
  systemctl stop consilium-codex.socket consilium-claude.socket agent-consilium.service consilium-egress.service
  echo 'first-install rollback: service stopped; data and source retained'
  exit 0
fi
[[ $previous == /opt/agent-consilium/releases/* && -f $previous/SOURCE_SHA ]] || exit 2
ln -s "$previous" "$root/revert"
mv -Tf "$root/revert" "$root/current"
systemctl restart agent-consilium.service consilium-egress.service consilium-codex.socket consilium-claude.socket
for i in {1..20}; do
  if curl --silent --fail --unix-socket /run/agent-consilium/api.sock http://localhost/health && systemctl is-active --quiet agent-consilium.service consilium-egress.service consilium-codex.socket consilium-claude.socket; then exit 0; fi
  sleep 1
done
exit 3
