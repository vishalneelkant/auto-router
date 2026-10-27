#!/usr/bin/env python3
"""
Auto Router - large file read guard.

This hook is intended for Copilot CLI's preToolUse hook.

Hook policy:
- Only inspect the `view` tool.
- Allow non-view tools unchanged.
- Allow targeted reads of large files.
- Allow missing/unreadable files so Copilot can return its normal tool error.
- Allow files with <= 350 lines.
- Route larger full-file reads to the bulk-reader and deny the original read
  only when a validated worker summary is returned.
- Allow the original read if worker dispatch fails.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from router.compat import COPILOT_READ_TOOL_NAMES, configure_utf8_stdio, env_value
from router.context import ContextCollector
from router.contracts import Operation, Risk, RouteRequest
from router.hook_handoff import (
    HookHandoffError,
    format_handoff_reason,
    read_hook_context,
    run_read_handoff,
)
from router.policy import DeterministicPolicyRouter
from router.registry import CapabilityRegistry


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
        ("lineStart", "lineEnd"),
        ("startLine", "endLine"),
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
                    "lineStart",
                    "lineEnd",
                    "startLine",
                    "endLine",
                    "offset",
                    "limit",
                )
            )

    for key in ("view_range", "viewRange"):
        view_range = tool_args.get(key)
        if (
            isinstance(view_range, list)
            and len(view_range) == 2
            and any(boundary is not None for boundary in view_range)
        ):
            return True
        if isinstance(view_range, dict) and any(
            view_range.get(boundary) is not None
            for boundary in (
                "start",
                "end",
                "start_line",
                "end_line",
                "lineStart",
                "lineEnd",
                "startLine",
                "endLine",
            )
        ):
            return True
        if isinstance(view_range, str) and view_range.strip():
            try:
                parsed_range = json.loads(view_range)
            except json.JSONDecodeError:
                parsed_range = None
            if isinstance(parsed_range, list) and len(parsed_range) == 2:
                return True

    return _contains_range_control(tool_args)


def _contains_range_control(value: Any) -> bool:
    if isinstance(value, dict):
        for key, nested_value in value.items():
            normalized_key = "".join(
                character for character in str(key).lower() if character.isalnum()
            )
            if normalized_key in {
                "offset",
                "limit",
                "start",
                "end",
                "linestart",
                "lineend",
                "startline",
                "endline",
                "range",
                "linerange",
                "viewrange",
            } and nested_value not in (None, "", [], {}):
                return True
            if _contains_range_control(nested_value):
                return True
        return False
    if isinstance(value, list):
        return any(_contains_range_control(item) for item in value)
    return False


def allow() -> int:
    emit("allow")
    return 0


def deny(reason: str) -> int:
    emit("deny", reason)
    return 0


def main() -> int:
    configure_utf8_stdio()
    try:
        if env_value("AUTO_ROUTER_NESTED") == "1":
            return allow()

        event = read_hook_input()

        tool_name = event.get("toolName")

        # Only file-read tools are guarded: Copilot CLI `view` and the
        # `read_file` names used by VS Code Copilot.
        if tool_name not in COPILOT_READ_TOOL_NAMES:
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
            collected = ContextCollector().collect(
                [path],
                cwd=Path.cwd(),
            )
        except (OSError, PermissionError):
            # Do not make the router responsible for normal file-access
            # errors. Let Copilot handle them.
            return allow()

        request = RouteRequest(
            schema_version=1,
            request_id=uuid.uuid4().hex,
            operation=Operation.READ,
            risk=Risk.LOW,
            context=collected.routing_context,
            references=(),
            payload={"paths": [str(path)]},
            intent="Read and summarize the complete file.",
            expected_output="summary",
        )
        decision = DeterministicPolicyRouter(
            CapabilityRegistry.from_default()
        ).route(request)

        if decision.capability.name != "bulk-reader":
            return allow()

        try:
            task, parent_model, parent_source = read_hook_context(event)
            handoff = run_read_handoff(
                json.dumps(event),
                worker_backend="copilot_cli",
                question=task,
                parent_model=parent_model,
                parent_model_source=parent_source,
            )
        except HookHandoffError as exc:
            print(
                f"[auto-router: worker unavailable; allowing full-file read: {exc}]",
                file=sys.stderr,
            )
            return allow()

        return deny(format_handoff_reason(handoff))

    except Exception as exc:
        # Never block a read because the router failed; a denied read wastes a turn.
        print(
            f"[auto-router: hook error; allowing read: {type(exc).__name__}: {exc}]",
            file=sys.stderr,
        )
        return allow()


if __name__ == "__main__":
    raise SystemExit(main())
