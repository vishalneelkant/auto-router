#!/usr/bin/env python3
"""Summarize large Claude Code Read calls using auto-router's shared policy."""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from router.compat import env_value
from router.context import ContextCollector
from router.contracts import Operation, Risk, RouteRequest
from router.hook_handoff import (
    HookHandoffError,
    format_handoff_reason,
    run_read_handoff,
)
from router.policy import DeterministicPolicyRouter
from router.registry import CapabilityRegistry


def emit(decision: str, reason: str | None = None) -> None:
    """Emit one Claude Code PreToolUse response."""
    hook_output: dict[str, str] = {
        "hookEventName": "PreToolUse",
        "permissionDecision": decision,
    }
    if reason:
        hook_output["permissionDecisionReason"] = reason

    print(json.dumps({"hookSpecificOutput": hook_output}, separators=(",", ":")))


def read_hook_input() -> dict[str, Any]:
    """Parse the Claude Code hook event from stdin."""
    raw = sys.stdin.read()
    if not raw.strip():
        raise ValueError("Hook received empty input")

    event = json.loads(raw)
    if not isinstance(event, dict):
        raise ValueError("Hook input must be a JSON object")
    return event


def get_tool_name(event: dict[str, Any]) -> str:
    tool_name = event.get("tool_name")
    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("Hook input must include a non-empty tool_name")
    return tool_name


def is_targeted_read(tool_input: dict[str, Any]) -> bool:
    """Claude Code's Read tool uses offset and limit for bounded reads."""
    return any(tool_input.get(key) is not None for key in ("offset", "limit"))


def allow() -> int:
    return 0


def deny(reason: str) -> int:
    emit("deny", reason)
    return 0


def main() -> int:
    try:
        if env_value("AUTO_ROUTER_NESTED") == "1":
            return allow()

        event = read_hook_input()
        if get_tool_name(event) != "Read":
            return allow()

        tool_input = event.get("tool_input")
        if not isinstance(tool_input, dict):
            raise ValueError("Read event must include a tool_input object")

        path_value = tool_input.get("file_path")
        if not isinstance(path_value, str) or not path_value.strip():
            raise ValueError("Read event must include a non-empty file_path")

        if is_targeted_read(tool_input):
            return allow()

        path = Path(path_value).expanduser()
        try:
            if not path.exists() or not path.is_file():
                return allow()

            collected = ContextCollector().collect([path], cwd=Path.cwd())
        except OSError:
            # Leave ordinary missing and unreadable path errors to Claude Code.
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
            handoff = run_read_handoff(
                json.dumps(event),
                worker_backend="claude_code_cli",
            )
        except HookHandoffError as exc:
            print(
                f"[auto-router: worker unavailable; allowing full-file read: {exc}]",
                file=sys.stderr,
            )
            return allow()

        return deny(format_handoff_reason(handoff))

    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        return deny(f"Auto-router could not evaluate the Claude Code hook event: {exc}")
    except Exception as exc:  # pragma: no cover - defensive last resort
        return deny(f"Auto-router Claude Code hook error: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
