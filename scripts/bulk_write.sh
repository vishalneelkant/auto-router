#!/usr/bin/env bash

set -euo pipefail

# Auto Router bulk writer
#
# Usage:
#   bulk-write --question "Generate repetitive wrappers matching this template" \
#     --paths src/Reference.java --targets src/First.java src/Second.java
#
# The script delegates routing, validation, cache, and worker selection.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ROUTER_CLI="$PROJECT_ROOT/router/cli.py"

question=""
worker_backend=""
parent_model=""
request_id=""
stage_output=false
allow_existing=false
repository_cwd="$PWD"
paths=()
targets=()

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

        --worker-backend)
            if [[ $# -lt 2 ]]; then
                echo "Error: --worker-backend requires a value" >&2
                exit 1
            fi
            worker_backend="$2"
            shift 2
            ;;

        --paths)
            shift
            while [[ $# -gt 0 && "$1" != --* ]]; do
                paths+=("$1")
                shift
            done
            ;;

        --targets)
            shift
            start_count=${#targets[@]}
            while [[ $# -gt 0 && "$1" != --* ]]; do
                targets+=("$1")
                shift
            done
            if [[ ${#targets[@]} -eq $start_count ]]; then
                echo "Error: --targets requires at least one path" >&2
                exit 1
            fi
            ;;

        --stage)
            stage_output=true
            shift
            ;;

        --allow-existing)
            allow_existing=true
            shift
            ;;

        --parent-model|--cwd|--request-id)
            if [[ $# -lt 2 ]]; then
                echo "Error: $1 requires a value" >&2
                exit 1
            fi
            if [[ "$1" == "--parent-model" ]]; then
                parent_model="$2"
            elif [[ "$1" == "--request-id" ]]; then
                request_id="$2"
            else
                repository_cwd="$2"
            fi
            shift 2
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
cd "$repository_cwd"

# Validate all files before building the request.
# This follows the Spotify behavior of failing loudly on bad paths.
for path in "${paths[@]}"; do
    if [[ ! -f "$path" || ! -r "$path" ]]; then
        echo "Error: file not found or unreadable: $path" >&2
        exit 1
    fi
done

expected_output="candidate_code"
if [[ ${#targets[@]} -gt 0 ]]; then
    expected_output="candidate_batch"
fi
router_args=(
    --operation generate \
    --risk low \
    --expected-output "$expected_output" \
    --question "$question" \
    --paths "${paths[@]}" \
    --references "${paths[@]}"
    --cwd "$PWD"
)
if [[ -n "$worker_backend" ]]; then
    router_args+=(--worker-backend "$worker_backend")
fi
if [[ ${#targets[@]} -gt 0 ]]; then
    router_args+=(--targets "${targets[@]}")
fi
if [[ -n "$parent_model" ]]; then
    router_args+=(--parent-model "$parent_model" --parent-model-source command_line)
fi
if [[ -n "$request_id" ]]; then
    router_args+=(--request-id "$request_id")
fi
if [[ "$stage_output" == "true" ]]; then
    router_args+=(--stage)
fi
if [[ "$allow_existing" == "true" ]]; then
    router_args+=(--allow-existing)
fi

python3 "$ROUTER_CLI" execute "${router_args[@]}"