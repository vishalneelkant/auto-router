"""Adapters for adding native-profile or skill guidance to host prompt hooks."""

from __future__ import annotations

import uuid
from typing import Any

from . import prompt_context
from .graph_sync import maybe_sync_in_background
from .parent_model import normalize_model
from .selection import format_profile_hint, recommend_profile
from .telemetry import record_event


_HINT_MARKER = "Auto Router profile recommendation:"
_SKILL_HINT_MARKER = "Auto Router skill recommendation:"


def process_prompt_event(
    host: str,
    event: dict[str, Any],
    *,
    enabled: bool = True,
) -> dict[str, Any]:
    normalized_host = host.strip().lower()
    if normalized_host in {"claude", "codex"}:
        prompt = event.get("prompt")
    elif normalized_host == "copilot":
        prompt = event.get("transformedPrompt")
        if not isinstance(prompt, str):
            prompt = event.get("prompt")
        if not isinstance(prompt, str):
            prompt = event.get("userPrompt")
    else:
        raise ValueError(f"Unsupported prompt-hook host: {host!r}.")

    if not isinstance(prompt, str) or not prompt.strip():
        return {}
    if _HINT_MARKER in prompt or _SKILL_HINT_MARKER in prompt:
        return {}

    prompt_context.save(
        prompt_context.session_key(event),
        prompt,
        normalize_model(event.get("model") or event.get("modelId")),
    )
    if not enabled:
        return {}

    maybe_sync_in_background(event.get("cwd"))

    recommendation = recommend_profile(prompt)
    if recommendation is None:
        return {}
    if normalized_host == "codex" and recommendation.kind == "skill":
        # The writer worker backends are Copilot and Claude CLIs, not Codex.
        return {}

    hint = format_profile_hint(normalized_host, recommendation)
    if recommendation.kind == "skill" and recommendation.profile_id == "bulk-writer":
        request_id = uuid.uuid4().hex
        worker_backend = (
            "claude_code_cli" if normalized_host == "claude" else "copilot_cli"
        )
        record_event(
            "profile_recommendation",
            profile="bulk-writer",
            worker_backend=worker_backend,
            request_id=request_id,
            host=normalized_host,
        )
        hint = (
            f"{hint} Pass --request-id {request_id} when invoking the skill wrapper."
        )
    if normalized_host == "claude":
        return {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": hint,
            }
        }
    return {"modifiedTransformedPrompt": f"{prompt.rstrip()}\n\n{hint}"}
