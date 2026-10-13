"""Content-hash cache primitives for Auto Router."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .compat import default_data_root, env_value, legacy_env_name


CACHE_ENTRY_SCHEMA_VERSION = 1
CACHE_KEY_SCHEMA_VERSION = 1
DEFAULT_CACHE_TTL_SECONDS = 24 * 60 * 60
DEFAULT_CACHE_MAX_TOTAL_BYTES = 50 * 1024 * 1024

CACHE_DIR_ENV = "AUTO_ROUTER_CACHE_DIR"
CACHE_DATA_DIR_ENV = "AUTO_ROUTER_DATA_DIR"
CACHE_TTL_ENV = "AUTO_ROUTER_CACHE_TTL_SECONDS"
CACHE_MAX_BYTES_ENV = "AUTO_ROUTER_CACHE_MAX_BYTES"
CACHE_DISABLED_ENV = "AUTO_ROUTER_CACHE_DISABLED"
CACHE_BYPASS_ENV = "AUTO_ROUTER_CACHE_BYPASS"
CACHE_SENSITIVE_ENV = "AUTO_ROUTER_CACHE_SENSITIVE"

_RAW_FIELD_SUFFIXES = (
    "_text",
    "_body",
    "_content",
    "_prompt",
    "_source",
    "_response",
)
_RAW_FIELD_NAMES = {
    "source",
    "prompt",
    "response",
    "raw_source",
    "raw_prompt",
    "raw_response",
    "source_text",
    "prompt_text",
    "response_text",
}


class CacheError(ValueError):
    """Raised when cache inputs are invalid."""


class CacheStorageError(RuntimeError):
    """Raised when cache persistence fails."""


@dataclass(frozen=True)
class CacheEntryMetadata:
    cache_key: str
    cache_path: str
    cache_state: str
    cache_entry_schema_version: int
    schema_version: int
    capability_version: int
    created_at: str
    last_accessed_at: str
    expires_at: str
    ttl_seconds: int
    age_seconds: float
    ttl_remaining_seconds: float
    size_bytes: int


@dataclass(frozen=True)
class CacheLookupResult:
    value: Any
    metadata: CacheEntryMetadata


@dataclass(frozen=True)
class CacheMaintenanceReport:
    removed_expired: int = 0
    removed_corrupt: int = 0
    evicted_for_size: int = 0
    total_bytes: int = 0
    entry_count: int = 0


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _to_utc_iso(value: dt.datetime | None = None) -> str:
    moment = value or _utc_now()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    return moment.astimezone(dt.timezone.utc).isoformat()


def _parse_utc_iso(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _truthy_env(name: str) -> bool:
    value = env_value(name)
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on", "enabled"}


def _positive_int_env(name: str, default: int) -> int:
    raw = env_value(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def default_cache_root() -> Path:
    configured = (
        os.getenv(CACHE_DIR_ENV)
        or os.getenv(CACHE_DATA_DIR_ENV)
        or os.getenv(legacy_env_name(CACHE_DIR_ENV))
        or os.getenv(legacy_env_name(CACHE_DATA_DIR_ENV))
    )
    if configured:
        return Path(configured).expanduser()
    return default_data_root() / "cache"


def _normalize_field_name(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name).strip().lower()).strip("_")


def _is_raw_content_field(name: Any) -> bool:
    normalized = _normalize_field_name(name)
    if not normalized:
        return False
    if normalized in _RAW_FIELD_NAMES:
        return True
    for suffix in _RAW_FIELD_SUFFIXES:
        if normalized.endswith(suffix):
            prefix = normalized[: -len(suffix)].strip("_")
            if prefix in {"", "raw"}:
                return True
            if prefix.endswith("_raw"):
                return True
    return False


def _is_json_primitive(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _canonical_sort_key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normalize_json_value(
    value: Any,
    *,
    strict_raw_fields: bool,
    field_path: str = "",
) -> Any:
    if isinstance(value, Mapping):
        normalized_items: list[tuple[str, Any]] = []
        for key, nested_value in value.items():
            key_text = str(key)
            if strict_raw_fields and _is_raw_content_field(key_text):
                location = f"{field_path}.{key_text}" if field_path else key_text
                raise CacheError(
                    f"Raw source/prompt fields are not allowed in cache input: {location}"
                )
            normalized_nested = _normalize_json_value(
                nested_value,
                strict_raw_fields=strict_raw_fields,
                field_path=f"{field_path}.{key_text}" if field_path else key_text,
            )
            normalized_items.append((key_text, normalized_nested))
        return {key: nested for key, nested in sorted(normalized_items, key=lambda item: item[0])}

    if isinstance(value, (list, tuple)):
        return [
            _normalize_json_value(
                item,
                strict_raw_fields=strict_raw_fields,
                field_path=f"{field_path}[{index}]",
            )
            for index, item in enumerate(value)
        ]

    if isinstance(value, set):
        normalized_items = [
            _normalize_json_value(
                item,
                strict_raw_fields=strict_raw_fields,
                field_path=f"{field_path}[{index}]",
            )
            for index, item in enumerate(value)
        ]
        return sorted(normalized_items, key=_canonical_sort_key)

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

    raise CacheError(
        f"Unsupported cache value at {field_path or '<root>'}: {type(value).__name__}"
    )


def normalize_request_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(metadata, Mapping):
        raise CacheError("Request metadata must be a mapping.")
    normalized = _normalize_json_value(metadata, strict_raw_fields=True)
    if not isinstance(normalized, dict):
        raise CacheError("Request metadata must normalize to an object.")
    return normalized


def normalize_repository_identity(identity: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(identity, Mapping):
        raise CacheError("Repository identity must be a mapping.")
    normalized = _normalize_json_value(identity, strict_raw_fields=False)
    if not isinstance(normalized, dict):
        raise CacheError("Repository identity must normalize to an object.")
    return normalized


def normalize_content_hashes(content_hashes: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(content_hashes, Mapping):
        raise CacheError("Content hashes must be a mapping.")
    normalized = _normalize_json_value(content_hashes, strict_raw_fields=False)
    if not isinstance(normalized, dict):
        raise CacheError("Content hashes must normalize to an object.")
    if not normalized:
        raise CacheError("At least one content hash is required for cache keys.")
    return normalized


def build_cache_key_document(
    *,
    schema_version: int,
    capability_version: int,
    request_metadata: Mapping[str, Any],
    repository_identity: Mapping[str, Any],
    commit_marker: str | None,
    content_hashes: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(schema_version, int) or schema_version < 1:
        raise CacheError("schema_version must be a positive integer.")
    if not isinstance(capability_version, int) or capability_version < 1:
        raise CacheError("capability_version must be a positive integer.")

    normalized_metadata = normalize_request_metadata(request_metadata)
    normalized_identity = normalize_repository_identity(repository_identity)
    normalized_hashes = normalize_content_hashes(content_hashes)
    normalized_commit_marker = None if commit_marker is None else str(commit_marker).strip()
    if not normalized_identity and not normalized_commit_marker:
        raise CacheError(
            "Repository identity or commit marker is required for cache keys."
        )

    document = {
        "schema_version": schema_version,
        "capability_version": capability_version,
        "request_metadata": normalized_metadata,
        "repository_identity": normalized_identity,
        "commit_marker": normalized_commit_marker,
        "content_hashes": normalized_hashes,
    }
    return document


def build_cache_key(document: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        document,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cache_entry_path(cache_root: Path, cache_key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", cache_key):
        raise CacheError("cache_key must be a 64-character lowercase hex string.")
    return cache_root / cache_key[:2] / cache_key[2:4] / f"{cache_key}.json"


class RouterCache:
    """Content-hash cache with TTL and size-based eviction."""

    def __init__(
        self,
        cache_root: Path | str | None = None,
        *,
        ttl_seconds: int | None = None,
        max_total_bytes: int | None = None,
        disabled: bool = False,
        bypass: bool = False,
        sensitive: bool = False,
    ) -> None:
        self.cache_root = Path(cache_root).expanduser() if cache_root is not None else default_cache_root()
        self.ttl_seconds = (
            ttl_seconds
            if isinstance(ttl_seconds, int) and ttl_seconds > 0
            else _positive_int_env(CACHE_TTL_ENV, DEFAULT_CACHE_TTL_SECONDS)
        )
        self.max_total_bytes = (
            max_total_bytes
            if isinstance(max_total_bytes, int) and max_total_bytes > 0
            else _positive_int_env(CACHE_MAX_BYTES_ENV, DEFAULT_CACHE_MAX_TOTAL_BYTES)
        )
        self.disabled = disabled or _truthy_env(CACHE_DISABLED_ENV)
        self.bypass = bypass or _truthy_env(CACHE_BYPASS_ENV)
        self.sensitive = sensitive or _truthy_env(CACHE_SENSITIVE_ENV)

    @classmethod
    def from_env(cls) -> "RouterCache":
        return cls()

    def build_key(
        self,
        *,
        schema_version: int,
        capability_version: int,
        request_metadata: Mapping[str, Any],
        repository_identity: Mapping[str, Any],
        commit_marker: str | None,
        content_hashes: Mapping[str, Any],
    ) -> str:
        document = build_cache_key_document(
            schema_version=schema_version,
            capability_version=capability_version,
            request_metadata=request_metadata,
            repository_identity=repository_identity,
            commit_marker=commit_marker,
            content_hashes=content_hashes,
        )
        return build_cache_key(document)

    def _is_active(self, *, bypass: bool = False, sensitive: bool = False) -> bool:
        return not (self.disabled or self.bypass or self.sensitive or bypass or sensitive)

    def _entry_file(self, cache_key: str) -> Path:
        return cache_entry_path(self.cache_root, cache_key)

    def _write_atomic(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = f".{path.stem}.{uuid.uuid4().hex}.tmp"
        temp_path = path.with_name(temp_name)
        try:
            temp_path.write_text(
                json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
                encoding="utf-8",
            )
            temp_path.replace(path)
        except OSError as exc:
            try:
                temp_path.unlink()
            except OSError:
                pass
            raise CacheStorageError(str(exc)) from exc

    def _read_entry(self, path: Path) -> tuple[dict[str, Any], int]:
        try:
            raw = path.read_text(encoding="utf-8")
            payload = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._remove_entry(path)
            raise CacheStorageError(str(exc)) from exc

        if not isinstance(payload, dict):
            self._remove_entry(path)
            raise CacheStorageError("Cache entry must be a JSON object.")
        try:
            size_bytes = path.stat().st_size
        except OSError:
            size_bytes = len(raw.encode("utf-8"))
        return payload, size_bytes

    def _remove_entry(self, path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            return
        current = path.parent
        while current != self.cache_root and current.is_dir():
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent

    def _cache_metadata(
        self,
        *,
        cache_key: str,
        path: Path,
        payload: Mapping[str, Any],
        size_bytes: int,
        cache_state: str,
        accessed_at: dt.datetime | None = None,
    ) -> CacheEntryMetadata:
        created_at = _parse_utc_iso(str(payload["created_at"]))
        expires_at = _parse_utc_iso(str(payload["expires_at"]))
        entry_schema_version = int(payload["cache_entry_schema_version"])
        schema_version = int(payload["schema_version"])
        capability_version = int(payload["capability_version"])
        current_time = accessed_at or _utc_now()
        file_mtime = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc)
        age_seconds = max((current_time - created_at).total_seconds(), 0.0)
        ttl_remaining_seconds = max((expires_at - current_time).total_seconds(), 0.0)
        return CacheEntryMetadata(
            cache_key=cache_key,
            cache_path=str(path),
            cache_state=cache_state,
            cache_entry_schema_version=entry_schema_version,
            schema_version=schema_version,
            capability_version=capability_version,
            created_at=_to_utc_iso(created_at),
            last_accessed_at=_to_utc_iso(file_mtime),
            expires_at=_to_utc_iso(expires_at),
            ttl_seconds=int(payload["ttl_seconds"]),
            age_seconds=age_seconds,
            ttl_remaining_seconds=ttl_remaining_seconds,
            size_bytes=size_bytes,
        )

    def lookup(
        self,
        *,
        schema_version: int,
        capability_version: int,
        request_metadata: Mapping[str, Any],
        repository_identity: Mapping[str, Any],
        commit_marker: str | None,
        content_hashes: Mapping[str, Any],
        bypass: bool = False,
        sensitive: bool = False,
    ) -> CacheLookupResult | None:
        if not self._is_active(bypass=bypass, sensitive=sensitive):
            return None

        cache_key = self.build_key(
            schema_version=schema_version,
            capability_version=capability_version,
            request_metadata=request_metadata,
            repository_identity=repository_identity,
            commit_marker=commit_marker,
            content_hashes=content_hashes,
        )
        path = self._entry_file(cache_key)
        if not path.exists():
            return None

        try:
            payload, size_bytes = self._read_entry(path)
        except CacheStorageError:
            return None

        if int(payload.get("cache_entry_schema_version", 0)) != CACHE_ENTRY_SCHEMA_VERSION:
            self._remove_entry(path)
            return None
        if payload.get("cache_key") != cache_key:
            self._remove_entry(path)
            return None

        try:
            expires_at = _parse_utc_iso(str(payload["expires_at"]))
        except (KeyError, TypeError, ValueError):
            self._remove_entry(path)
            return None

        now = _utc_now()
        if expires_at <= now:
            self._remove_entry(path)
            return None

        try:
            os.utime(path, None)
        except OSError:
            pass

        metadata = self._cache_metadata(
            cache_key=cache_key,
            path=path,
            payload=payload,
            size_bytes=size_bytes,
            cache_state="hit",
            accessed_at=now,
        )
        return CacheLookupResult(value=payload["value"], metadata=metadata)

    def store(
        self,
        value: Any,
        *,
        schema_version: int,
        capability_version: int,
        request_metadata: Mapping[str, Any],
        repository_identity: Mapping[str, Any],
        commit_marker: str | None,
        content_hashes: Mapping[str, Any],
        ttl_seconds: int | None = None,
        bypass: bool = False,
        sensitive: bool = False,
    ) -> CacheEntryMetadata | None:
        if not self._is_active(bypass=bypass, sensitive=sensitive):
            return None

        ttl = ttl_seconds if isinstance(ttl_seconds, int) and ttl_seconds > 0 else self.ttl_seconds
        if ttl <= 0:
            raise CacheError("ttl_seconds must be a positive integer.")

        cache_key = self.build_key(
            schema_version=schema_version,
            capability_version=capability_version,
            request_metadata=request_metadata,
            repository_identity=repository_identity,
            commit_marker=commit_marker,
            content_hashes=content_hashes,
        )
        path = self._entry_file(cache_key)
        now = _utc_now()
        expires_at = now + dt.timedelta(seconds=ttl)

        normalized_value = _normalize_json_value(
            value,
            strict_raw_fields=True,
            field_path="value",
        )
        payload = {
            "cache_entry_schema_version": CACHE_ENTRY_SCHEMA_VERSION,
            "schema_version": schema_version,
            "capability_version": capability_version,
            "cache_key": cache_key,
            "created_at": _to_utc_iso(now),
            "expires_at": _to_utc_iso(expires_at),
            "ttl_seconds": ttl,
            "value": normalized_value,
        }
        self._write_atomic(path, payload)
        self.maintenance()
        if not path.exists():
            return None

        size_bytes = path.stat().st_size
        return self._cache_metadata(
            cache_key=cache_key,
            path=path,
            payload=payload,
            size_bytes=size_bytes,
            cache_state="stored",
            accessed_at=now,
        )

    def maintenance(self) -> CacheMaintenanceReport:
        if not self.cache_root.exists():
            return CacheMaintenanceReport()

        removed_expired = 0
        removed_corrupt = 0
        valid_entries: list[tuple[Path, dt.datetime, int]] = []

        for path in self.cache_root.rglob("*.json"):
            if not path.is_file():
                continue
            try:
                payload, size_bytes = self._read_entry(path)
            except CacheStorageError:
                removed_corrupt += 1
                continue

            if int(payload.get("cache_entry_schema_version", 0)) != CACHE_ENTRY_SCHEMA_VERSION:
                self._remove_entry(path)
                removed_corrupt += 1
                continue

            try:
                expires_at = _parse_utc_iso(str(payload["expires_at"]))
            except (KeyError, TypeError, ValueError):
                self._remove_entry(path)
                removed_corrupt += 1
                continue

            if expires_at <= _utc_now():
                self._remove_entry(path)
                removed_expired += 1
                continue

            try:
                mtime = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc)
            except OSError:
                mtime = _utc_now()
            valid_entries.append((path, mtime, size_bytes))

        total_bytes = sum(size for _, _, size in valid_entries)
        evicted_for_size = 0
        if self.max_total_bytes > 0 and total_bytes > self.max_total_bytes:
            for path, _, size_bytes in sorted(valid_entries, key=lambda item: item[1]):
                if total_bytes <= self.max_total_bytes:
                    break
                self._remove_entry(path)
                total_bytes -= size_bytes
                evicted_for_size += 1

        remaining_count = 0
        if self.cache_root.exists():
            remaining_count = sum(1 for path in self.cache_root.rglob("*.json") if path.is_file())

        return CacheMaintenanceReport(
            removed_expired=removed_expired,
            removed_corrupt=removed_corrupt,
            evicted_for_size=evicted_for_size,
            total_bytes=total_bytes,
            entry_count=remaining_count,
        )


__all__ = [
    "CACHE_ENTRY_SCHEMA_VERSION",
    "CACHE_KEY_SCHEMA_VERSION",
    "CACHE_DIR_ENV",
    "CACHE_DATA_DIR_ENV",
    "CACHE_TTL_ENV",
    "CACHE_MAX_BYTES_ENV",
    "CACHE_DISABLED_ENV",
    "CACHE_BYPASS_ENV",
    "CACHE_SENSITIVE_ENV",
    "CacheEntryMetadata",
    "CacheError",
    "CacheLookupResult",
    "CacheMaintenanceReport",
    "CacheStorageError",
    "RouterCache",
    "build_cache_key",
    "build_cache_key_document",
    "cache_entry_path",
    "default_cache_root",
    "normalize_content_hashes",
    "normalize_repository_identity",
    "normalize_request_metadata",
]
