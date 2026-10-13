#!/usr/bin/env python3

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from router.compat import migrate_legacy_data


def main() -> int:
    try:
        report = migrate_legacy_data()
    except (OSError, ValueError) as exc:
        print(f"Error: unable to migrate legacy auto-router data: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(asdict(report), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
