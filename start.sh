#!/bin/bash
# Private Consilium panel; legacy OpenRouter is never an automatic fallback.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd)
exec python3 "$root/ops/tunnel.py" "${1:?existing authorized admin SSH host required}"
