#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ROUTER_CLI="$PROJECT_ROOT/router/cli.py"

if [[ ! -f "$ROUTER_CLI" ]]; then
    echo "Error: router CLI not found: $ROUTER_CLI" >&2
    exit 1
fi

exec python3 "$ROUTER_CLI" report "$@"
