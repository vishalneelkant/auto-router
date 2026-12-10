#!/usr/bin/env python3
"""Launch the zero-dependency Auto Router staged-writer MCP server."""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from router.compat import configure_utf8_stdio  # noqa: E402
from router.writer_mcp import serve_stdio  # noqa: E402
from router.writer_store import WriterStoreError  # noqa: E402


def main() -> int:
    configure_utf8_stdio()
    try:
        return serve_stdio()
    except WriterStoreError as exc:
        print(f"auto-router-writer refused startup [{exc.code}]: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
