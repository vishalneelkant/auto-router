"""Short-lived, redacted store that carries the user's prompt from the prompt hook to read hooks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping

from .compat import default_data_root, env_value

ENABLED_ENV = "AUTO_ROUTER_PROMPT_CONTEXT_ENABLED"
TTL_ENV = "AUTO_ROUTER_PROMPT_CONTEXT_TTL_SECONDS"
MAX_CHARS_ENV = "AUTO_ROUTER_PROMPT_CONTEXT_MAX_CHARS"
DEFAULT_TTL_SECONDS = 600
DEFAULT_MAX_CHARS = 2000
SCHEMA_VERSION = 1
STALE_SWEEP_LIMIT = 20
REDACTION = "[redacted]"

_SECRET_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b([\w-]*(?:api[_-]?key|secret|token|passw(?:or)?d|credential|authorization)[\w-]*)"
        r"(\s*[:=]\s*)[\"']?[^\s\"',;]+"
    ),
    re.compile(r"\b(?:sk|ghp|gho|ghs|github_pat|xox[a-z])[-_][A-Za-z0-9_-]{12,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
    re.compile(r"\b[A-Za-z0-9+/_-]{40,}={0,2}"),
)
_HINT_MARKER = "Auto Router profile recommendation:"


def redact(text: str) -> str:
    """Replace secret-looking substrings with a placeholder."""
    redacted = _SECRET_PATTERNS[0].sub(f"Bearer {REDACTION}", text)
    redacted = _SECRET_PATTERNS[1].sub(rf"\1\2{REDACTION}", redacted)
    for pattern in _SECRET_PATTERNS[2:]:
        redacted = pattern.sub(REDACTION, redacted)
    return redacted


def _positive_int(name: str, default: int) -> int:
    try:
        value = int(env_value(name, str(default)) or default)
    except ValueError:
        return default
    return value if value > 0 else default


def is_enabled() -> bool:
    return (env_value(ENABLED_ENV, "true") or "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def session_key(event: Mapping[str, Any]) -> str:
    """Prefer the host session id; fall back to the working directory."""
    for name in ("session_id", "sessionId"):
        value = event.get(name)
        if isinstance(value, str) and value.strip():
            return f"session:{value.strip()}"
    cwd = event.get("cwd")
    normalized = os.path.normcase(os.path.abspath(cwd if isinstance(cwd, str) and cwd else os.getcwd()))
    return f"cwd:{normalized}"


def _state_directory() -> Path:
    base = env_value("AUTO_ROUTER_DATA_DIR")
    root = Path(base).expanduser() if base else default_data_root()
    return root / "state" / "prompt"


def _entry_path(key: str) -> Path:
    return _state_directory() / f"{hashlib.sha256(key.encode('utf-8')).hexdigest()}.json"


def save(key: str, prompt: str, model: str | None = None) -> bool:
    """Persist the redacted prompt atomically. Never raises."""
    if not is_enabled():
        return False
    try:
        text = redact(prompt.split(_HINT_MARKER, 1)[0]).strip()
        if not text:
            return False
        text = text[: _positive_int(MAX_CHARS_ENV, DEFAULT_MAX_CHARS)]
        directory = _state_directory()
        directory.mkdir(parents=True, exist_ok=True)
        entry = {
            "schema_version": SCHEMA_VERSION,
            "saved_at": time.time(),
            "prompt": text,
            "model": model,
        }
        descriptor, temp_name = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(entry, handle, ensure_ascii=False)
            os.replace(temp_name, _entry_path(key))
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
        _sweep_stale(directory)
        return True
    except Exception as exc:  # noqa: BLE001 - hooks must never fail because of this store
        print(f"[auto-router: prompt context not saved: {exc}]", file=sys.stderr)
        return False


def load(key: str) -> dict[str, Any] | None:
    """Return the stored entry if it is fresh, otherwise None. Never raises."""
    if not is_enabled():
        return None
    try:
        path = _entry_path(key)
        entry = json.loads(path.read_text(encoding="utf-8"))
        saved_at = float(entry["saved_at"])
        prompt = entry["prompt"]
    except Exception:  # noqa: BLE001 - a missing or unreadable entry just means no stored prompt
        return None
    if time.time() - saved_at > _positive_int(TTL_ENV, DEFAULT_TTL_SECONDS):
        return None
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    return {"prompt": prompt, "model": entry.get("model")}


def _sweep_stale(directory: Path) -> None:
    ttl = _positive_int(TTL_ENV, DEFAULT_TTL_SECONDS)
    cutoff = time.time() - ttl
    removed = 0
    for path in directory.glob("*.json"):
        if removed >= STALE_SWEEP_LIMIT:
            return
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
