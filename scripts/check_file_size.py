#!/usr/bin/env python3
"""
Copilot Router - large file read guard.

This hook is intended for Copilot CLI's preToolUse hook.

MVP policy:
- Only inspect the `view` tool.
- Allow non-view tools unchanged.
- Allow targeted reads of large files.
- Allow missing/unreadable files so Copilot can return its normal tool error.
- Allow files with <= 350 lines.
- Deny full-file reads of files with > 350 lines.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

MAX_LINES = 350


def emit(decision: str, reason: str | None = None) -> None:
    """Emit exactly one JSON object to stdout."""
    result: dict[str, str] = {"permissionDecision": decision}

    if reason:
        result["permissionDecisionReason"] = reason

    print(json.dumps(result, separators=(",", ":")))


def read_hook_input() -> dict[str, Any]:
    """Read and normalize the JSON event received from Copilot CLI."""
    raw = sys.stdin.read()

    if not raw.strip():
        raise ValueError("Hook received empty input")

    data = json.loads(raw)

    if not isinstance(data, dict):
        raise ValueError("Hook input must be a JSON object")

    return data


def parse_tool_args(value: Any) -> dict[str, Any]:
    """
    Normalize toolArgs.

    Copilot CLI documentation describes toolArgs as a JSON string for command
    hooks. We also accept an object so the script is tolerant of compatible
    invocation formats.
    """
    if isinstance(value, dict):
        return value

    if isinstance(value, str):
        if not value.strip():
            raise ValueError("toolArgs is empty")

        parsed = json.loads(value)

        if not isinstance(parsed, dict):
            raise ValueError("toolArgs JSON must be an object")

        return parsed

    raise ValueError("toolArgs must be a JSON object or JSON string")


def get_path(tool_args: dict[str, Any]) -> str | None:
    """Extract the path used by Copilot's view tool."""
    for key in ("path", "filePath", "file_path"):
        value = tool_args.get(key)

        if isinstance(value, str) and value.strip():
            return value

    return None


def is_targeted_read(tool_args: dict[str, Any]) -> bool:
    """
    Detect whether Copilot requested a bounded read.

    We support the common forms used by file-read tools:
      - offset + limit
      - line_start + line_end
      - start_line + end_line
      - start + end

    A supplied limit/end boundary is enough to treat the request as targeted.
    """
    range_pairs = (
        ("offset", "limit"),
        ("line_start", "line_end"),
        ("start_line", "end_line"),
        ("start", "end"),
    )

    for start_key, end_key in range_pairs:
        start = tool_args.get(start_key)
        end = tool_args.get(end_key)

        if end is not None:
            return True

        if start is not None:
            return True

    # Some tool schemas use a single range object.
    for key in ("range", "line_range"):
        value = tool_args.get(key)
        if isinstance(value, dict):
            return any(
                value.get(boundary) is not None
                for boundary in (
                    "start",
                    "end",
                    "start_line",
                    "end_line",
                    "offset",
                    "limit",
                )
            )

    return False


def count_lines(path: Path) -> int:
    """
    Count lines without decoding the entire file.

    A final partial line counts as one line, matching typical line-count
    semantics for source files.
    """
    with path.open("rb") as file:
        newline_count = 0
        has_data = False
        last_byte = b""

        while True:
            chunk = file.read(1024 * 1024)

            if not chunk:
                break

            has_data = True
            newline_count += chunk.count(b"\n")
            last_byte = chunk[-1:]

    if not has_data:
        return 0

    return newline_count + (0 if last_byte == b"\n" else 1)


def allow() -> int:
    emit("allow")
    return 0


def deny(reason: str) -> int:
    emit("deny", reason)
    return 0


def main() -> int:
    try:
        if os.getenv("COPILOT_ROUTER_NESTED") == "1":
            return allow()

        event = read_hook_input()

        tool_name = event.get("toolName")

        # The MVP only guards Copilot's view tool.
        if tool_name != "view":
            return allow()

        tool_args = parse_tool_args(event.get("toolArgs"))

        path_value = get_path(tool_args)

        # If we cannot identify a path, do not interfere with Copilot's
        # normal tool validation/error handling.
        if path_value is None:
            return allow()

        # A bounded read is intentionally allowed even when the underlying
        # file is very large.
        if is_targeted_read(tool_args):
            return allow()

        path = Path(path_value).expanduser()

        # Let Copilot's normal `view` tool report missing/unreadable paths.
        if not path.exists() or not path.is_file():
            return allow()

        try:
            line_count = count_lines(path)
        except (OSError, PermissionError):
            # Do not make the router responsible for normal file-access
            # errors. Let Copilot handle them.
            return allow()

        if line_count <= MAX_LINES:
            return allow()

        return deny(
            f"Full-file read blocked by Copilot Router: "
            f"'{path_value}' contains approximately {line_count} lines, "
            f"exceeding the {MAX_LINES}-line limit. "
            f"Use the bulk-reader skill for a summary, then perform a "
            f"targeted read for the relevant lines."
        )

    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        # Returning a structured deny is safer than crashing because
        # preToolUse command hooks are fail-closed on non-timeout errors.
        return deny(f"Copilot Router could not evaluate the tool call: {exc}")

    except Exception as exc:  # pragma: no cover - defensive last resort
        return deny(f"Copilot Router hook error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
