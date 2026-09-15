#!/usr/bin/env bash

set -euo pipefail

# Copilot Router bulk writer
#
# Usage:
#   bulk-write \
#     --question "Explain the payment flow" \
#     --paths src/PaymentService.java src/PaymentGateway.java
#
# The script delegates routing, validation, cache, and worker selection.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ROUTER_CLI="$PROJECT_ROOT/router/cli.py"

question=""
paths=()

while [[ $# -gt 0 ]]; do
    case "$1" in
        --question)
            if [[ $# -lt 2 ]]; then
                echo "Error: --question requires a value" >&2
                exit 1
            fi
            question="$2"
            shift 2
            ;;

        --paths)
            shift
            while [[ $# -gt 0 && "$1" != --* ]]; do
                paths+=("$1")
                shift
            done
            ;;

        *)
            echo "Error: unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

if [[ -z "$question" ]]; then
    echo "Error: --question is required" >&2
    exit 1
fi

if [[ ${#paths[@]} -eq 0 ]]; then
    echo "Error: --paths is required" >&2
    exit 1
fi

if [[ ! -f "$ROUTER_CLI" ]]; then
    echo "Error: router CLI not found: $ROUTER_CLI" >&2
    exit 1
fi

# Validate all files before building the request.
# This follows the Spotify behavior of failing loudly on bad paths.
for path in "${paths[@]}"; do
    if [[ ! -f "$path" || ! -r "$path" ]]; then
        echo "Error: file not found or unreadable: $path" >&2
        exit 1
    fi
done

python3 "$ROUTER_CLI" execute \
    --operation generate \
    --risk low \
    --expected-output candidate_code \
    --question "$question" \
    --paths "${paths[@]}" \
    --references "${paths[@]}"