"""Redacted JSONL telemetry helpers for Auto Router."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .compat import default_data_root, legacy_env_name


TELEMETRY_EVENT_SCHEMA_VERSION = 1
TELEMETRY_FILE_ENV = "AUTO_ROUTER_TELEMETRY_FILE"
TELEMETRY_DATA_DIR_ENV = "AUTO_ROUTER_DATA_DIR"
DEFAULT_TELEMETRY_FILE_NAME = "telemetry.jsonl"

_SENSITIVE_FIELD_NAMES = {
    "source",
    "prompt",
    "response",
    "secret",
    "token",
    "credential",
    "password",
    "passwd",
    "message",
    "content",
    "text",
    "body",
    "input",
    "output",
    "query",
    "payload",
    "data",
    "value",
    "result",
}
_SENSITIVE_FIELD_NAMES_EXACT = {
    "api_key",
    "apikey",
    "auth_token",
    "authorization",
    "access_token",
    "refresh_token",
    "id_token",
    "client_secret",
    "bearer_token",
}
_SAFE_SUFFIXES = (
    "_hash",
    "_digest",
    "_id",
    "_kind",
    "_type",
    "_status",
    "_state",
    "_count",
    "_total",
    "_rate",
    "_ms",
    "_seconds",
    "_bytes",
    "_length",
    "_version",
    "_marker",
    "_name",
    "_path",
    "_code",
    "_reason",
    "_limit",
    "_size",
    "_age",
    "_ttl",
    "_tokens",
    "_chars",
)


class TelemetryError(ValueError):
    """Raised when telemetry inputs are invalid."""


@dataclass(frozen=True)
class TelemetryRecorder:
    destination: Path
    emit_errors: bool = True

    def record_event(
        self,
        event_type: str,
        *,
        timestamp: dt.datetime | str | None = None,
        **fields: Any,
    ) -> bool:
        try:
            event = build_event(event_type, timestamp=timestamp, **fields)
            return _append_event(self.destination, event, emit_errors=self.emit_errors)
        except (TelemetryError, TypeError, ValueError) as exc:
            if self.emit_errors:
                print(f"[auto-router: telemetry unavailable: {exc}]", file=sys.stderr)
            return False


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _to_utc_iso(value: dt.datetime | str | None = None) -> str:
    if value is None:
        moment = _utc_now()
    elif isinstance(value, str):
        return value
    else:
        moment = value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    return moment.astimezone(dt.timezone.utc).isoformat()


def _normalize_field_name(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def telemetry_path() -> Path:
    configured = os.getenv(TELEMETRY_FILE_ENV)
    if configured:
        return Path(configured).expanduser()

    data_dir = os.getenv(TELEMETRY_DATA_DIR_ENV)
    if data_dir:
        return Path(data_dir).expanduser() / DEFAULT_TELEMETRY_FILE_NAME

    legacy_file = legacy_env_name(TELEMETRY_FILE_ENV)
    configured = os.getenv(legacy_file) if legacy_file else None
    if configured:
        return Path(configured).expanduser()

    legacy_data_dir = legacy_env_name(TELEMETRY_DATA_DIR_ENV)
    data_dir = os.getenv(legacy_data_dir) if legacy_data_dir else None
    if data_dir:
        return Path(data_dir).expanduser() / DEFAULT_TELEMETRY_FILE_NAME

    return default_data_root() / DEFAULT_TELEMETRY_FILE_NAME


def _is_sensitive_key(name: Any) -> bool:
    normalized = _normalize_field_name(name)
    if not normalized:
        return False
    if normalized in _SENSITIVE_FIELD_NAMES_EXACT:
        return True
    if any(normalized.endswith(suffix) for suffix in _SAFE_SUFFIXES):
        return False
    parts = [part for part in normalized.split("_") if part]
    if not parts:
        return False
    return any(part in _SENSITIVE_FIELD_NAMES for part in parts)


def _is_json_primitive(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _canonical_sort_key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sanitize_value(value: Any, *, field_path: str = "") -> Any:
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for key, nested_value in value.items():
            key_text = str(key)
            if _is_sensitive_key(key_text):
                sanitized[key_text] = "[redacted]"
                continue
            sanitized_value = _sanitize_value(
                nested_value,
                field_path=f"{field_path}.{key_text}" if field_path else key_text,
            )
            sanitized[key_text] = sanitized_value
        return {key: sanitized[key] for key in sorted(sanitized)}

    if isinstance(value, (list, tuple)):
        return [
            _sanitize_value(item, field_path=f"{field_path}[{index}]")
            for index, item in enumerate(value)
        ]

    if isinstance(value, set):
        items = [
            _sanitize_value(item, field_path=f"{field_path}[{index}]")
            for index, item in enumerate(value)
        ]
        return sorted(items, key=_canonical_sort_key)

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, dt.datetime):
        return _to_utc_iso(value)

    if isinstance(value, dt.date):
        return dt.datetime(
            value.year,
            value.month,
            value.day,
            tzinfo=dt.timezone.utc,
        ).isoformat()

    if isinstance(value, bytes):
        return value.hex()

    if _is_json_primitive(value):
        return value

    return str(value)


def sanitize_event_payload(payload: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(payload, Mapping):
        raise TelemetryError("Telemetry payload must be a mapping.")
    sanitized: dict[str, Any] = {}
    redacted: list[str] = []
    for key, value in payload.items():
        key_text = str(key)
        if _is_sensitive_key(key_text):
            sanitized[key_text] = "[redacted]"
            redacted.append(key_text)
            continue
        sanitized[key_text] = _sanitize_value(value, field_path=key_text)
    return {key: sanitized[key] for key in sorted(sanitized)}, redacted


def build_event(
    event_type: str,
    *,
    timestamp: dt.datetime | str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    if not isinstance(event_type, str) or not event_type.strip():
        raise TelemetryError("event_type must be a non-empty string.")

    reserved = {"schema_version", "event_type", "timestamp"}
    collisions = reserved.intersection(fields)
    if collisions:
        raise TelemetryError(
            "Telemetry event fields may not include reserved keys: "
            + ", ".join(sorted(collisions))
        )

    sanitized_fields, _ = sanitize_event_payload(fields)
    event = {
        "schema_version": TELEMETRY_EVENT_SCHEMA_VERSION,
        "event_type": event_type,
        "timestamp": _to_utc_iso(timestamp),
    }
    event.update(sanitized_fields)
    return event


def _append_event(destination: Path, event: Mapping[str, Any], *, emit_errors: bool) -> bool:
    try:
        destination = Path(destination).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("a", encoding="utf-8") as file:
            file.write(json.dumps(event, separators=(",", ":"), ensure_ascii=False) + "\n")
        return True
    except (OSError, TypeError, ValueError) as exc:
        if emit_errors:
            print(f"[auto-router: telemetry unavailable: {exc}]", file=sys.stderr)
        return False


def record_event(
    event_type: str,
    *,
    destination: Path | str | None = None,
    timestamp: dt.datetime | str | None = None,
    emit_errors: bool = True,
    **fields: Any,
) -> bool:
    recorder = TelemetryRecorder(
        destination=Path(destination).expanduser() if destination is not None else telemetry_path(),
        emit_errors=emit_errors,
    )
    return recorder.record_event(event_type, timestamp=timestamp, **fields)


def record_route_attempt(
    *,
    destination: Path | str | None = None,
    timestamp: dt.datetime | str | None = None,
    emit_errors: bool = True,
    **fields: Any,
) -> bool:
    return record_event(
        "route_attempt",
        destination=destination,
        timestamp=timestamp,
        emit_errors=emit_errors,
        **fields,
    )


def record_route_result(
    *,
    destination: Path | str | None = None,
    timestamp: dt.datetime | str | None = None,
    emit_errors: bool = True,
    operation: str | None = None,
    profile: str | None = None,
    model: str | None = None,
    route: str | None = None,
    route_status: str | None = None,
    success: bool | None = None,
    fallback_used: bool | None = None,
    cache_hit: bool | None = None,
    validation_failed: bool | None = None,
    retry_count: int | None = None,
    duration_ms: int | float | None = None,
    **fields: Any,
) -> bool:
    payload = {
        "operation": operation,
        "profile": profile,
        "model": model,
        "route": route,
        "route_status": route_status,
        "success": success,
        "fallback_used": fallback_used,
        "cache_hit": cache_hit,
        "validation_failed": validation_failed,
        "retry_count": retry_count,
        "duration_ms": duration_ms,
    }
    payload.update(fields)
    filtered = {key: value for key, value in payload.items() if value is not None}
    return record_event(
        "route_result",
        destination=destination,
        timestamp=timestamp,
        emit_errors=emit_errors,
        **filtered,
    )


def record_cache_event(
    *,
    destination: Path | str | None = None,
    timestamp: dt.datetime | str | None = None,
    emit_errors: bool = True,
    cache_hit: bool | None = None,
    cache_state: str | None = None,
    cache_key: str | None = None,
    cache_age_seconds: int | float | None = None,
    cache_ttl_remaining_seconds: int | float | None = None,
    cache_size_bytes: int | None = None,
    **fields: Any,
) -> bool:
    payload = {
        "cache_hit": cache_hit,
        "cache_state": cache_state,
        "cache_key": cache_key,
        "cache_age_seconds": cache_age_seconds,
        "cache_ttl_remaining_seconds": cache_ttl_remaining_seconds,
        "cache_size_bytes": cache_size_bytes,
    }
    payload.update(fields)
    filtered = {key: value for key, value in payload.items() if value is not None}
    return record_event(
        "cache_event",
        destination=destination,
        timestamp=timestamp,
        emit_errors=emit_errors,
        **filtered,
    )


def record_validation_event(
    *,
    destination: Path | str | None = None,
    timestamp: dt.datetime | str | None = None,
    emit_errors: bool = True,
    validation_failed: bool = True,
    validation_status: str | None = None,
    validation_kind: str | None = None,
    error_code: str | None = None,
    retry_count: int | None = None,
    **fields: Any,
) -> bool:
    payload = {
        "validation_failed": validation_failed,
        "validation_status": validation_status,
        "validation_kind": validation_kind,
        "error_code": error_code,
        "retry_count": retry_count,
    }
    payload.update(fields)
    filtered = {key: value for key, value in payload.items() if value is not None}
    return record_event(
        "validation_event",
        destination=destination,
        timestamp=timestamp,
        emit_errors=emit_errors,
        **filtered,
    )


def record_retry_event(
    *,
    destination: Path | str | None = None,
    timestamp: dt.datetime | str | None = None,
    emit_errors: bool = True,
    retry_count: int = 1,
    route: str | None = None,
    reason: str | None = None,
    **fields: Any,
) -> bool:
    payload = {
        "retry_count": retry_count,
        "route": route,
        "reason": reason,
    }
    payload.update(fields)
    filtered = {key: value for key, value in payload.items() if value is not None}
    return record_event(
        "retry_event",
        destination=destination,
        timestamp=timestamp,
        emit_errors=emit_errors,
        **filtered,
    )


__all__ = [
    "DEFAULT_TELEMETRY_FILE_NAME",
    "TELEMETRY_DATA_DIR_ENV",
    "TELEMETRY_EVENT_SCHEMA_VERSION",
    "TELEMETRY_FILE_ENV",
    "TelemetryError",
    "TelemetryRecorder",
    "build_event",
    "record_cache_event",
    "record_event",
    "record_retry_event",
    "record_route_attempt",
    "record_route_result",
    "record_validation_event",
    "sanitize_event_payload",
    "telemetry_path",
]
