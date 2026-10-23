#!/usr/bin/env python3

from __future__ import annotations

import sys
from pathlib import Path

_ROUTER_DIR = Path(__file__).resolve().parent.parent
if str(_ROUTER_DIR) not in sys.path:
    sys.path.insert(0, str(_ROUTER_DIR))

from router.compat import configure_utf8_stdio  # noqa: E402
from router.gain import (  # noqa: E402 — path must be set first
    ModelPricing,
    PricingCatalog,
    ReadResult,
    TokenRecord,
    build_report,
    filter_events,
    load_pricing,
    normalize_token_record,
    parse_since,
    print_human_report,
    read_events,
    read_events_with_stats,
    run_report,
)


def main() -> int:
    configure_utf8_stdio()
    return run_report(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
