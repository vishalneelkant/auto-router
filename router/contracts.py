"""Versioned routing contracts for Auto Router."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite
from typing import Any, TypeAlias, TypeVar


SCHEMA_VERSION = 1

JsonPrimitive: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonPrimitive | list["JsonValue"] | dict[str, "JsonValue"]


class ContractError(ValueError):
    """Raised when a routing contract cannot be parsed or serialized."""


class Operation(str, Enum):
    """Supported routing operations."""

    READ = "read"
    SEARCH = "search"
    GENERATE = "generate"
    EDIT = "edit"
    DEBUG = "debug"
    REVIEW = "review"
    TEST = "test"
    ARCHITECTURE = "architecture"
    ANALYSIS = "analysis"


class Risk(str, Enum):
    """Request and capability risk levels."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ExecutionKind(str, Enum):
    """How a capability is executed."""

    WORKER = "worker"
    HOST_ACTION = "host_action"
    FALLBACK = "fallback"


class ReferenceRequirement(str, Enum):
    """How strongly a capability depends on references."""

    REQUIRED = "required"
    OPTIONAL = "optional"
    NONE = "none"


TEnum = TypeVar("TEnum", bound=Enum)


def _require_exact_keys(
    payload: dict[str, Any],
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    optional = optional or set()
    missing = required - payload.keys()
    unknown = payload.keys() - required - optional
    if missing:
        raise ContractError(
            f"Missing required fields: {', '.join(sorted(missing))}"
        )
    if unknown:
        raise ContractError(
            f"Unknown fields: {', '.join(sorted(unknown))}"
        )


def _parse_dict(payload: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ContractError(f"Field '{field_name}' must be a JSON object.")
    return payload


def _parse_non_empty_string(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f"Field '{field_name}' must be non-empty text.")
    return value


def _parse_optional_string(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    return _parse_non_empty_string(value, field_name)


def _parse_optional_numeric(value: Any, field_name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractError(f"Field '{field_name}' must be numeric.")
    if not isfinite(float(value)):
        raise ContractError(f"Field '{field_name}' must not contain NaN or infinity.")
    return float(value)


def _parse_bool(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise ContractError(f"Field '{field_name}' must be a boolean.")
    return value


def _parse_non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(f"Field '{field_name}' must be an integer.")
    if value < 0:
        raise ContractError(f"Field '{field_name}' must be non-negative.")
    return value


def _parse_positive_int(value: Any, field_name: str) -> int:
    parsed = _parse_non_negative_int(value, field_name)
    if parsed == 0:
        raise ContractError(f"Field '{field_name}' must be greater than zero.")
    return parsed


def _parse_enum(enum_type: type[TEnum], value: Any, field_name: str) -> TEnum:
    if not isinstance(value, str):
        raise ContractError(f"Field '{field_name}' must be text.")
    try:
        return enum_type(value)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in enum_type)
        raise ContractError(
            f"Field '{field_name}' must be one of: {allowed}"
        ) from exc


def _parse_string_sequence(value: Any, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ContractError(f"Field '{field_name}' must be a list of strings.")
    items: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ContractError(
                f"Field '{field_name}' item {index} must be non-empty text."
            )
        items.append(item)
    return tuple(items)


def _validate_json_value(value: Any, field_name: str) -> JsonValue:
    if isinstance(value, str) or value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if isinstance(value, bool):
            raise ContractError(
                f"Field '{field_name}' contains an invalid boolean value."
            )
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ContractError(
                f"Field '{field_name}' must not contain NaN or infinity."
            )
        return value
    if isinstance(value, list):
        return [
            _validate_json_value(item, f"{field_name}[{index}]")
            for index, item in enumerate(value)
        ]
    if isinstance(value, dict):
        validated: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ContractError(
                    f"Field '{field_name}' contains a non-text object key."
                )
            validated[key] = _validate_json_value(item, f"{field_name}.{key}")
        return validated
    raise ContractError(f"Field '{field_name}' must be JSON-compatible data.")


def _parse_json_object(value: Any, field_name: str) -> dict[str, JsonValue]:
    payload = _parse_dict(value, field_name)
    return {
        key: _validate_json_value(item, f"{field_name}.{key}")
        for key, item in payload.items()
    }


@dataclass(frozen=True, slots=True)
class RoutingContext:
    """Repository and workspace context used for routing."""

    repository: str
    cwd: str | None = None
    branch: str | None = None
    file_count: int = 0
    line_count: int = 0
    token_count: int = 0
    total_bytes: int = 0
    estimated_context_tokens: int = 0
    context_usage_percent: float | None = None
    independent_task_count: int = 0
    has_reference_pattern: bool = False
    contains_binary: bool = False
    contains_sensitive_paths: bool = False
    explicit_context_usage: bool = False
    reference_count: int = 0
    has_uncommitted_changes: bool = False
    has_untracked_files: bool = False

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> RoutingContext:
        payload = _parse_dict(payload, "RoutingContext")
        _require_exact_keys(
            payload,
            {"repository"},
            {
                "cwd",
                "branch",
                "file_count",
                "line_count",
                "token_count",
                "total_bytes",
                "estimated_context_tokens",
                "context_usage_percent",
                "independent_task_count",
                "has_reference_pattern",
                "contains_binary",
                "contains_sensitive_paths",
                "explicit_context_usage",
                "reference_count",
                "has_uncommitted_changes",
                "has_untracked_files",
            },
        )
        return cls(
            repository=_parse_non_empty_string(payload["repository"], "repository"),
            cwd=_parse_optional_string(payload.get("cwd"), "cwd"),
            branch=_parse_optional_string(payload.get("branch"), "branch"),
            file_count=_parse_non_negative_int(payload.get("file_count", 0), "file_count"),
            line_count=_parse_non_negative_int(payload.get("line_count", 0), "line_count"),
            token_count=_parse_non_negative_int(payload.get("token_count", 0), "token_count"),
            total_bytes=_parse_non_negative_int(payload.get("total_bytes", 0), "total_bytes"),
            estimated_context_tokens=_parse_non_negative_int(
                payload.get("estimated_context_tokens", 0),
                "estimated_context_tokens",
            ),
            context_usage_percent=_parse_optional_numeric(
                payload.get("context_usage_percent"),
                "context_usage_percent",
            ),
            independent_task_count=_parse_non_negative_int(
                payload.get("independent_task_count", 0),
                "independent_task_count",
            ),
            has_reference_pattern=_parse_bool(
                payload.get("has_reference_pattern", False),
                "has_reference_pattern",
            ),
            contains_binary=_parse_bool(
                payload.get("contains_binary", False),
                "contains_binary",
            ),
            contains_sensitive_paths=_parse_bool(
                payload.get("contains_sensitive_paths", False),
                "contains_sensitive_paths",
            ),
            explicit_context_usage=_parse_bool(
                payload.get(
                    "explicit_context_usage",
                    payload.get("context_usage_percent") is not None,
                ),
                "explicit_context_usage",
            ),
            reference_count=_parse_non_negative_int(
                payload.get("reference_count", 0),
                "reference_count",
            ),
            has_uncommitted_changes=_parse_bool(
                payload.get("has_uncommitted_changes", False),
                "has_uncommitted_changes",
            ),
            has_untracked_files=_parse_bool(
                payload.get("has_untracked_files", False),
                "has_untracked_files",
            ),
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "repository": self.repository,
            "cwd": self.cwd,
            "branch": self.branch,
            "file_count": self.file_count,
            "line_count": self.line_count,
            "token_count": self.token_count,
            "total_bytes": self.total_bytes,
            "estimated_context_tokens": self.estimated_context_tokens,
            "context_usage_percent": self.context_usage_percent,
            "independent_task_count": self.independent_task_count,
            "has_reference_pattern": self.has_reference_pattern,
            "contains_binary": self.contains_binary,
            "contains_sensitive_paths": self.contains_sensitive_paths,
            "explicit_context_usage": self.explicit_context_usage,
            "reference_count": self.reference_count,
            "has_uncommitted_changes": self.has_uncommitted_changes,
            "has_untracked_files": self.has_untracked_files,
        }


@dataclass(frozen=True, slots=True)
class CapabilityPolicy:
    """Policy data that decides how a capability may execute."""

    operations: tuple[Operation, ...]
    execution_kind: ExecutionKind
    risk_ceiling: Risk
    reference_requirement: ReferenceRequirement
    line_threshold: int
    file_threshold: int
    token_threshold: int
    timeout_seconds: int
    output_schema: str
    min_independent_tasks: int = 0
    min_token_threshold: int = 0
    description: str | None = None
    max_output_files: int = 3
    max_output_chars: int = 0

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CapabilityPolicy:
        payload = _parse_dict(payload, "CapabilityPolicy")
        _require_exact_keys(
            payload,
            {
                "operations",
                "execution_kind",
                "risk_ceiling",
                "reference_requirement",
                "line_threshold",
                "file_threshold",
                "token_threshold",
                "timeout_seconds",
                "output_schema",
            },
            {
                "description", "min_independent_tasks", "min_token_threshold",
                "max_output_files", "max_output_chars",
            },
        )
        operations = _parse_string_sequence(payload["operations"], "operations")
        parsed_operations = tuple(
            _parse_enum(Operation, operation, "operations") for operation in operations
        )
        if len(set(parsed_operations)) != len(parsed_operations):
            raise ContractError("Field 'operations' must not contain duplicates.")

        return cls(
            description=_parse_optional_string(payload.get("description"), "description"),
            operations=parsed_operations,
            execution_kind=_parse_enum(
                ExecutionKind,
                payload["execution_kind"],
                "execution_kind",
            ),
            risk_ceiling=_parse_enum(Risk, payload["risk_ceiling"], "risk_ceiling"),
            reference_requirement=_parse_enum(
                ReferenceRequirement,
                payload["reference_requirement"],
                "reference_requirement",
            ),
            line_threshold=_parse_non_negative_int(
                payload["line_threshold"],
                "line_threshold",
            ),
            file_threshold=_parse_non_negative_int(
                payload["file_threshold"],
                "file_threshold",
            ),
            token_threshold=_parse_non_negative_int(
                payload["token_threshold"],
                "token_threshold",
            ),
            timeout_seconds=_parse_positive_int(
                payload["timeout_seconds"],
                "timeout_seconds",
            ),
            output_schema=_parse_non_empty_string(
                payload["output_schema"],
                "output_schema",
            ),
            min_independent_tasks=_parse_non_negative_int(
                payload.get("min_independent_tasks", 0),
                "min_independent_tasks",
            ),
            min_token_threshold=_parse_non_negative_int(
                payload.get("min_token_threshold", 0),
                "min_token_threshold",
            ),
            max_output_files=_parse_positive_int(
                payload.get("max_output_files", 3), "max_output_files"
            ),
            max_output_chars=_parse_non_negative_int(
                payload.get("max_output_chars", 0), "max_output_chars"
            ),
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "description": self.description,
            "operations": [operation.value for operation in self.operations],
            "execution_kind": self.execution_kind.value,
            "risk_ceiling": self.risk_ceiling.value,
            "reference_requirement": self.reference_requirement.value,
            "line_threshold": self.line_threshold,
            "file_threshold": self.file_threshold,
            "token_threshold": self.token_threshold,
            "timeout_seconds": self.timeout_seconds,
            "output_schema": self.output_schema,
            "min_independent_tasks": self.min_independent_tasks,
            "min_token_threshold": self.min_token_threshold,
            "max_output_files": self.max_output_files,
            "max_output_chars": self.max_output_chars,
        }


@dataclass(frozen=True, slots=True)
class Capability:
    """A named routing capability with policy and optional worker binding."""

    name: str
    policy: CapabilityPolicy
    worker_profile: str | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> Capability:
        payload = _parse_dict(payload, "Capability")
        _require_exact_keys(
            payload,
            {"name", "policy"},
            {"worker_profile"},
        )
        return cls(
            name=_parse_non_empty_string(payload["name"], "name"),
            policy=CapabilityPolicy.from_dict(payload["policy"]),
            worker_profile=_parse_optional_string(
                payload.get("worker_profile"),
                "worker_profile",
            ),
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "name": self.name,
            "policy": self.policy.to_dict(),
            "worker_profile": self.worker_profile,
        }


@dataclass(frozen=True, slots=True)
class RouteRequest:
    """A versioned request that needs routing."""

    schema_version: int
    request_id: str
    operation: Operation
    risk: Risk
    context: RoutingContext
    references: tuple[str, ...]
    payload: dict[str, JsonValue]
    intent: str | None = None
    expected_output: str | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> RouteRequest:
        payload = _parse_dict(payload, "RouteRequest")
        _require_exact_keys(
            payload,
            {
                "schema_version",
                "request_id",
                "operation",
                "risk",
                "context",
                "references",
                "payload",
            },
            {"intent", "expected_output"},
        )
        schema_version = _parse_non_negative_int(payload["schema_version"], "schema_version")
        if schema_version != SCHEMA_VERSION:
            raise ContractError(
                f"Unsupported schema version: {schema_version!r}"
            )
        payload_object = _parse_json_object(payload["payload"], "payload")
        intent = _parse_optional_string(payload.get("intent"), "intent")
        if intent is None and "intent" in payload_object:
            intent = _parse_optional_string(payload_object.pop("intent"), "payload.intent")
        elif "intent" in payload_object:
            extracted_intent = _parse_optional_string(payload_object.pop("intent"), "payload.intent")
            if intent != extracted_intent:
                raise ContractError("Field 'intent' must match payload.intent when both are provided.")

        expected_output = _parse_optional_string(
            payload.get("expected_output"),
            "expected_output",
        )
        if expected_output is None and "expected_output" in payload_object:
            expected_output = _parse_optional_string(
                payload_object.pop("expected_output"),
                "payload.expected_output",
            )
        elif "expected_output" in payload_object:
            extracted_expected_output = _parse_optional_string(
                payload_object.pop("expected_output"),
                "payload.expected_output",
            )
            if expected_output != extracted_expected_output:
                raise ContractError(
                    "Field 'expected_output' must match payload.expected_output when both are provided."
                )
        return cls(
            schema_version=schema_version,
            request_id=_parse_non_empty_string(payload["request_id"], "request_id"),
            operation=_parse_enum(Operation, payload["operation"], "operation"),
            risk=_parse_enum(Risk, payload["risk"], "risk"),
            context=RoutingContext.from_dict(payload["context"]),
            references=_parse_string_sequence(payload["references"], "references"),
            intent=intent,
            expected_output=expected_output,
            payload=payload_object,
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "operation": self.operation.value,
            "risk": self.risk.value,
            "context": self.context.to_dict(),
            "references": list(self.references),
            "intent": self.intent,
            "expected_output": self.expected_output,
            "payload": self.payload,
        }


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """A routing decision pointing at a specific capability."""

    schema_version: int
    request_id: str
    capability: Capability
    execution_kind: ExecutionKind
    result_schema: str
    reason: str
    payload: dict[str, JsonValue]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> RouteDecision:
        payload = _parse_dict(payload, "RouteDecision")
        _require_exact_keys(
            payload,
            {
                "schema_version",
                "request_id",
                "capability",
                "execution_kind",
                "result_schema",
                "reason",
                "payload",
            },
        )
        schema_version = _parse_non_negative_int(payload["schema_version"], "schema_version")
        if schema_version != SCHEMA_VERSION:
            raise ContractError(
                f"Unsupported schema version: {schema_version!r}"
            )
        return cls(
            schema_version=schema_version,
            request_id=_parse_non_empty_string(payload["request_id"], "request_id"),
            capability=Capability.from_dict(payload["capability"]),
            execution_kind=_parse_enum(
                ExecutionKind,
                payload["execution_kind"],
                "execution_kind",
            ),
            result_schema=_parse_non_empty_string(
                payload["result_schema"],
                "result_schema",
            ),
            reason=_parse_non_empty_string(payload["reason"], "reason"),
            payload=_parse_json_object(payload["payload"], "payload"),
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "capability": self.capability.to_dict(),
            "execution_kind": self.execution_kind.value,
            "result_schema": self.result_schema,
            "reason": self.reason,
            "payload": self.payload,
        }


@dataclass(frozen=True, slots=True)
class WorkerResult:
    """A worker-executed result envelope."""

    schema_version: int
    request_id: str
    capability: str
    execution_kind: ExecutionKind
    output_schema: str
    summary: str
    references: tuple[str, ...]
    payload: dict[str, JsonValue]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> WorkerResult:
        return _parse_result_payload(
            payload,
            "WorkerResult",
            ExecutionKind.WORKER,
            cls,
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "capability": self.capability,
            "execution_kind": self.execution_kind.value,
            "output_schema": self.output_schema,
            "summary": self.summary,
            "references": list(self.references),
            "payload": self.payload,
        }


@dataclass(frozen=True, slots=True)
class HostActionResult:
    """A host-action result envelope."""

    schema_version: int
    request_id: str
    capability: str
    execution_kind: ExecutionKind
    output_schema: str
    summary: str
    references: tuple[str, ...]
    payload: dict[str, JsonValue]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> HostActionResult:
        return _parse_result_payload(
            payload,
            "HostActionResult",
            ExecutionKind.HOST_ACTION,
            cls,
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "capability": self.capability,
            "execution_kind": self.execution_kind.value,
            "output_schema": self.output_schema,
            "summary": self.summary,
            "references": list(self.references),
            "payload": self.payload,
        }


@dataclass(frozen=True, slots=True)
class FallbackResult:
    """A fallback result envelope."""

    schema_version: int
    request_id: str
    capability: str
    execution_kind: ExecutionKind
    output_schema: str
    summary: str
    references: tuple[str, ...]
    payload: dict[str, JsonValue]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> FallbackResult:
        return _parse_result_payload(
            payload,
            "FallbackResult",
            ExecutionKind.FALLBACK,
            cls,
        )

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "request_id": self.request_id,
            "capability": self.capability,
            "execution_kind": self.execution_kind.value,
            "output_schema": self.output_schema,
            "summary": self.summary,
            "references": list(self.references),
            "payload": self.payload,
        }


def _parse_result_payload(
    payload: dict[str, Any],
    contract_name: str,
    expected_kind: ExecutionKind,
    cls: type[WorkerResult] | type[HostActionResult] | type[FallbackResult],
):
    payload = _parse_dict(payload, contract_name)
    _require_exact_keys(
        payload,
        {
            "schema_version",
            "request_id",
            "capability",
            "execution_kind",
            "output_schema",
            "summary",
            "references",
            "payload",
        },
    )
    schema_version = _parse_non_negative_int(payload["schema_version"], "schema_version")
    if schema_version != SCHEMA_VERSION:
        raise ContractError(f"Unsupported schema version: {schema_version!r}")
    execution_kind = _parse_enum(
        ExecutionKind,
        payload["execution_kind"],
        "execution_kind",
    )
    if execution_kind is not expected_kind:
        raise ContractError(
            f"Field 'execution_kind' must be '{expected_kind.value}'."
        )
    return cls(
        schema_version=schema_version,
        request_id=_parse_non_empty_string(payload["request_id"], "request_id"),
        capability=_parse_non_empty_string(payload["capability"], "capability"),
        execution_kind=execution_kind,
        output_schema=_parse_non_empty_string(payload["output_schema"], "output_schema"),
        summary=_parse_non_empty_string(payload["summary"], "summary"),
        references=_parse_string_sequence(payload["references"], "references"),
        payload=_parse_json_object(payload["payload"], "payload"),
    )


__all__ = [
    "SCHEMA_VERSION",
    "Capability",
    "CapabilityPolicy",
    "ContractError",
    "ExecutionKind",
    "FallbackResult",
    "HostActionResult",
    "JsonPrimitive",
    "JsonValue",
    "Operation",
    "ReferenceRequirement",
    "Risk",
    "RouteDecision",
    "RouteRequest",
    "RoutingContext",
    "WorkerResult",
]
