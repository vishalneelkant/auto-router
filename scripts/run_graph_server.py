#!/usr/bin/env python3
"""Start the code-review-graph MCP server, reusing an existing install when present."""

from __future__ import annotations

import shutil
import subprocess
import sys

PACKAGE_SPEC = "code-review-graph==2.3.9"
SERVE_ARGS = ["serve"]


def resolve_command() -> list[str] | None:
    """Prefer a user-installed binary; otherwise fetch the pinned release on demand."""
    installed = shutil.which("code-review-graph")
    if installed:
        return [installed, *SERVE_ARGS]
    uvx = shutil.which("uvx")
    if uvx:
        return [uvx, PACKAGE_SPEC, *SERVE_ARGS]
    pipx = shutil.which("pipx")
    if pipx:
        return [pipx, "run", PACKAGE_SPEC, *SERVE_ARGS]
    return None


def main() -> int:
    command = resolve_command()
    if command is None:
        print(
            "code-review-graph is not installed and neither uvx nor pipx is available. "
            "Install uv (https://docs.astral.sh/uv/) or run: pip install " + PACKAGE_SPEC,
            file=sys.stderr,
        )
        return 1
    try:
        return_code = subprocess.call(command)
    except OSError as exc:
        print(
            f"code-review-graph MCP server could not start via {command[0]}: {exc}",
            file=sys.stderr,
        )
        return 1
    if return_code != 0:
        print(
            f"code-review-graph MCP server exited unsuccessfully via {command[0]} "
            f"(exit code {return_code}). Graph tools are unavailable; check the "
            "server diagnostics above.",
            file=sys.stderr,
        )
        return return_code if return_code > 0 else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
