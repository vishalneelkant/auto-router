"""Adapters for adding profile guidance to native host prompt hooks."""

from __future__ import annotations

from typing import Any

from . import prompt_context
from .parent_model import normalize_model
from .selection import format_profile_hint, recommend_profile


_HINT_MARKER = "Auto Router profile recommendation:"


def process_prompt_event(
    host: str,
    event: dict[str, Any],
    *,
    enabled: bool = True,
) -> dict[str, Any]:
    normalized_host = host.strip().lower()
    if normalized_host == "claude":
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
    if _HINT_MARKER in prompt:
        return {}

    prompt_context.save(
        prompt_context.session_key(event),
        prompt,
        normalize_model(event.get("model") or event.get("modelId")),
    )
    if not enabled:
        return {}

    recommendation = recommend_profile(prompt)
    if recommendation is None:
        return {}

    hint = format_profile_hint(normalized_host, recommendation)
    if normalized_host == "claude":
        return {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": hint,
            }
        }
    return {"modifiedTransformedPrompt": f"{prompt.rstrip()}\n\n{hint}"}
