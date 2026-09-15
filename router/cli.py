from __future__ import annotations

import sys
from pathlib import Path

if __package__:
    from .dispatcher import main
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from router.dispatcher import main


if __name__ == "__main__":  # pragma: no cover - module entrypoint
    raise SystemExit(main())
