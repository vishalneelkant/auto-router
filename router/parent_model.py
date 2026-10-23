"""Detect the model driving the host session so savings are priced against it."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

from . import prompt_context
from .compat import env_value

PARENT_MODEL_ENV = "AUTO_ROUTER_PARENT_MODEL"
TRANSCRIPT_TAIL_BYTES = 64 * 1024
_EVENT_MODEL_FIELDS = ("model", "modelId", "model_id")
_DATE_SUFFIX = re.compile(r"-\d{8}$")
_DASHED_VERSION = re.compile(r"^(claude-[a-z]+)-(\d+)-(\d+)$")

Provider = Callable[[Mapping[str, Any]], str | None]


def normalize_model(model: object) -> str | None:
    """Canonicalise ids such as 'Claude-Opus-4-8-20250101' to 'claude-opus-4.8'."""
    if not isinstance(model, str):
        return None
    name = model.strip().lower()
    if not name:
        return None
    name = name.rsplit("/", 1)[-1]
    name = _DATE_SUFFIX.sub("", name)
    return _DASHED_VERSION.sub(r"\1-\2.\3", name)


def _from_environment(_event: Mapping[str, Any]) -> str | None:
    return normalize_model(env_value(PARENT_MODEL_ENV))


def _from_event(event: Mapping[str, Any]) -> str | None:
    for field_name in _EVENT_MODEL_FIELDS:
        model = normalize_model(event.get(field_name))
        if model:
            return model
    return None


def _from_claude_transcript(event: Mapping[str, Any]) -> str | None:
    transcript = event.get("transcript_path")
    if not isinstance(transcript, str) or not transcript:
        return None
    try:
        with Path(transcript).open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        message = record.get("message") if isinstance(record, dict) else None
        model = normalize_model(message.get("model")) if isinstance(message, dict) else None
        if model and not model.startswith("<"):
            return model
    return None


def _from_copilot_config(_event: Mapping[str, Any]) -> str | None:
    config = Path.home() / ".copilot" / "config.json"
    try:
        text = config.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r'^\s*"model"\s*:\s*"([^"]+)"', text, re.MULTILINE)
    return normalize_model(match.group(1)) if match else None


def _from_prompt_context(event: Mapping[str, Any]) -> str | None:
    entry = prompt_context.load(prompt_context.session_key(event))
    return normalize_model(entry.get("model")) if entry else None


PROVIDERS: tuple[tuple[str, Provider], ...] = (
    ("env", _from_environment),
    ("hook_event", _from_event),
    ("claude_transcript", _from_claude_transcript),
    ("copilot_config", _from_copilot_config),
    ("prompt_context", _from_prompt_context),
)


def detect_parent_model(event: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Return (model, source); both None when nothing identifies the model."""
    for source, provider in PROVIDERS:
        try:
            model = provider(event)
        except Exception:  # noqa: BLE001 - detection is best effort and must not block hooks
            continue
        if model:
            return model, source
    return None, None
