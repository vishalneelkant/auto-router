#!/usr/bin/env python3
"""Antigravity lifecycle hook adapter for Auto Router."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from router import prompt_context  # noqa: E402
from router.compat import configure_utf8_stdio, env_value  # noqa: E402
from router.graph_sync import maybe_sync_in_background  # noqa: E402
from router.context import ContextCollector  # noqa: E402
from router.contracts import Operation, Risk, RouteRequest  # noqa: E402
from router.hook_handoff import format_native_read_recommendation  # noqa: E402
from router.parent_model import normalize_model  # noqa: E402
from router.policy import DeterministicPolicyRouter  # noqa: E402
from router.registry import CapabilityRegistry  # noqa: E402
from router.selection import (  # noqa: E402
    profile_for,
    recommend_profile,
    selection_enabled_from_environment,
)
from scripts.check_file_size import is_targeted_read  # noqa: E402

_GEMINI_DIR = (Path.home() / ".gemini").resolve()


def _emit(payload: dict[str, Any]) -> int:
    print(json.dumps(payload, separators=(",", ":")))
    return 0


def _allow() -> int:
    return _emit({"decision": "allow"})


def _deny(reason: str) -> int:
    return _emit({"decision": "deny", "reason": reason})


def _session_event(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "sessionId": event.get("conversationId"),
        "cwd": event.get("cwd"),
    }


def _handle_pre_invocation(event: dict[str, Any]) -> int:
    if not selection_enabled_from_environment():
        return _emit({})

    prompt = event.get("lastUserInput")
    if not isinstance(prompt, str) or not prompt.strip():
        return _emit({})

    key = prompt_context.session_key(_session_event(event))
    redacted_prompt = prompt_context.redact(prompt).strip()
    existing = prompt_context.load(key)
    if existing and existing.get("prompt") == redacted_prompt:
        return _emit({})

    prompt_context.save(
        key,
        prompt,
        normalize_model(event.get("modelName")),
    )

    maybe_sync_in_background(event.get("cwd"))

    recommendation = recommend_profile(prompt)
    if recommendation is None or recommendation.kind == "skill":
        return _emit({})

    profile = profile_for("copilot", recommendation.tier)
    hint = (
        f"Auto Router profile recommendation: {profile.agent_name}. "
        f"If delegating, use invoke_subagent with TypeName=\"{profile.agent_name}\"; "
        "keep host in control, respect user model choices."
    )
    return _emit(
        {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": hint,
                    }
                }
            ]
        }
    )


def _extract_path(args: dict[str, Any]) -> str | None:
    for key in ("Path", "path", "filePath", "file_path"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _is_antigravity_internal(path: Path) -> bool:
    try:
        resolved = path.resolve()
        return resolved == _GEMINI_DIR or _GEMINI_DIR in resolved.parents
    except OSError:
        return False


def _handle_pre_tool_use(event: dict[str, Any]) -> int:
    if env_value("AUTO_ROUTER_NESTED") == "1":
        return _allow()

    tool_call = event.get("toolCall")
    if not isinstance(tool_call, dict) or tool_call.get("name") != "read_file":
        return _allow()

    args = tool_call.get("args")
    if not isinstance(args, dict):
        return _allow()

    path_value = _extract_path(args)
    if path_value is None:
        return _allow()

    if args.get("ByteOffset") is not None or is_targeted_read(args):
        return _allow()

    cwd_raw = event.get("cwd")
    cwd = Path(cwd_raw).expanduser() if isinstance(cwd_raw, str) and cwd_raw.strip() else Path.cwd()
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        path = cwd / path

    if _is_antigravity_internal(path) or not path.exists() or not path.is_file():
        return _allow()

    collected = ContextCollector().collect([path], cwd=cwd)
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
    decision = DeterministicPolicyRouter(CapabilityRegistry.from_default()).route(request)
    if decision.capability.name != "bulk-reader":
        return _allow()

    key = prompt_context.session_key(_session_event(event))
    stored = prompt_context.load(key)
    task = stored["prompt"] if stored else event.get("lastUserInput")
    if not isinstance(task, str) or not task.strip():
        task = None

    reason = format_native_read_recommendation(
        "copilot",
        str(path),
        collected.routing_context.token_count,
        decision.capability.policy.token_threshold,
        task,
    )
    if reason is None:
        return _allow()
    return _deny(reason)


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Antigravity hook adapter for Auto Router.")
    parser.add_argument("--event", choices=("PreInvocation", "PreToolUse"), required=True)
    args = parser.parse_args()

    try:
        raw = sys.stdin.read()
        event: Any = json.loads(raw) if raw.strip() else {}
        if not isinstance(event, dict):
            return _emit({} if args.event == "PreInvocation" else {"decision": "allow"})
        if args.event == "PreInvocation":
            return _handle_pre_invocation(event)
        return _handle_pre_tool_use(event)
    except Exception as exc:  # noqa: BLE001 - hooks must fail open
        print(
            f"[auto-router: hook error; failing open: {type(exc).__name__}: {exc}]",
            file=sys.stderr,
        )
        return _emit({} if args.event == "PreInvocation" else {"decision": "allow"})


if __name__ == "__main__":
    raise SystemExit(main())
