#!/bin/bash
set -euo pipefail
[[ $EUID -eq 0 ]] || exit 1
root=/opt/agent-consilium/current
sha=${1:?exact installed SHA}
[[ $(cat "$root/SOURCE_SHA") == "$sha" && -f $root/consilium/native_proxy.py ]] || exit 2
[[ -d /run/synoptic-runtime && $(stat -c %u /run/synoptic-runtime) == 1000 ]] || exit 3
install -m 644 "$root/ops/consilium-native.socket" "$root/ops/consilium-native@.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now consilium-native.socket
systemctl is-active --quiet consilium-native.socket
