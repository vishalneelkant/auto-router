#!/usr/bin/env bash

set -euo pipefail

# Copilot Router bulk writer
#
# Usage:
#   bulk-write \
#     --question "Explain the payment flow" \
#     --paths src/PaymentService.java src/PaymentGateway.java
#
# The script does NOT select a model.
# It delegates the "bulk-writer" profile to workers/resolver.py.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
RESOLVER="$PROJECT_ROOT/workers/resolver.py"

PROFILE_NAME="bulk-writer"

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

if [[ ! -f "$RESOLVER" ]]; then
    echo "Error: resolver not found: $RESOLVER" >&2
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

# Temporary request file.
message_file="$(mktemp "${TMPDIR:-/tmp}/copilot-router-bulk-write.XXXXXX")"

cleanup() {
    rm -f "$message_file"
}

trap cleanup EXIT

# Keep file boundaries explicit.
for path in "${paths[@]}"; do
    {
        printf '<file path="%s">\n' "$path"
        cat "$path"
        printf '\n</file>\n\n'
    } >> "$message_file"
done

printf 'Question: %s\n' "$question" >> "$message_file"

# Approximate input token count for visibility.
char_count="$(wc -c < "$message_file" | tr -d ' ')"
approx_tokens=$((char_count / 4))

echo "[copilot-router: ~$approx_tokens input tokens | delegated to $PROFILE_NAME]" >&2

# Delegate model/profile selection to the resolver.
python3 "$RESOLVER" \
    --profile "$PROFILE_NAME" \
    --input-file "$message_file"