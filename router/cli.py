from __future__ import annotations

import sys
from pathlib import Path

if __package__:
    from .compat import configure_utf8_stdio
    from .dispatcher import main
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from router.compat import configure_utf8_stdio
    from router.dispatcher import main


def console_main() -> int:
    configure_utf8_stdio()
    return main()


if __name__ == "__main__":  # pragma: no cover - module entrypoint
    raise SystemExit(console_main())
