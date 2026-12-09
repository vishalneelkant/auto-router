#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROUTER_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROUTER_ROOT))

from router.compat import configure_utf8_stdio
from router.selection import selection_enabled_from_environment
from router.selection_hook import process_prompt_event


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="Add deterministic native-agent profile guidance to a host prompt."
    )
    parser.add_argument("--host", choices=("claude", "copilot", "codex"), required=True)
    args = parser.parse_args()

    try:
        enabled = selection_enabled_from_environment()
    except ValueError as exc:
        print(f"Auto Router selection disabled: {exc}", file=sys.stderr)
        print("{}")
        return 0

    try:
        event: Any = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(f"Auto Router selection received invalid hook JSON: {exc}", file=sys.stderr)
        print("{}")
        return 0
    if not isinstance(event, dict):
        print("Auto Router selection received a non-object hook event.", file=sys.stderr)
        print("{}")
        return 0

    try:
        result = process_prompt_event(args.host, event, enabled=enabled)
    except ValueError as exc:
        print(f"Auto Router selection could not process the hook event: {exc}", file=sys.stderr)
        print("{}")
        return 0

    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
