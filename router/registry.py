"""YAML-backed capability registry for Copilot Router."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml

from .contracts import (
    SCHEMA_VERSION,
    Capability,
    ContractError,
    ExecutionKind,
    Operation,
    ReferenceRequirement,
)


DEFAULT_CAPABILITIES_PATH = Path(__file__).resolve().parents[1] / "config" / "capabilities.yaml"


class RegistryError(ContractError):
    """Raised when the capability registry configuration is invalid."""


@dataclass(frozen=True, slots=True)
class CapabilityRegistry:
    """Loads and validates routed capabilities from YAML."""

    _path: Path
    _capabilities: tuple[Capability, ...]

    def __init__(self, path: str | Path | None = None) -> None:
        resolved_path = Path(path) if path is not None else DEFAULT_CAPABILITIES_PATH
        capabilities = self._load(resolved_path)
        object.__setattr__(self, "_path", resolved_path)
        object.__setattr__(self, "_capabilities", capabilities)

    @property
    def path(self) -> Path:
        return self._path

    @property
    def schema_version(self) -> int:
        return SCHEMA_VERSION

    def list(self) -> list[Capability]:
        return list(self._capabilities)

    def get(self, name: str) -> Capability:
        for capability in self._capabilities:
            if capability.name == name:
                return capability
        raise KeyError(name)

    @classmethod
    def from_default(cls) -> CapabilityRegistry:
        return cls(DEFAULT_CAPABILITIES_PATH)

    def _load(self, path: Path) -> tuple[Capability, ...]:
        try:
            with path.open(encoding="utf-8") as file:
                payload = yaml.safe_load(file)
        except OSError as exc:
            raise RegistryError(f"Unable to read capability registry: {path}") from exc
        except yaml.YAMLError as exc:
            raise RegistryError(f"Invalid capability YAML: {path}") from exc

        if not isinstance(payload, dict):
            raise RegistryError("Capability registry must be a JSON-compatible object.")

        _require_exact_keys(payload, {"schema_version", "capabilities"})
        schema_version = _parse_non_negative_int(payload["schema_version"], "schema_version")
        if schema_version != SCHEMA_VERSION:
            raise RegistryError(f"Unsupported capability schema version: {schema_version!r}")

        capabilities_payload = payload["capabilities"]
        if not isinstance(capabilities_payload, dict) or not capabilities_payload:
            raise RegistryError("Capability registry must contain a capabilities mapping.")

        capabilities: list[Capability] = []
        for name, entry in capabilities_payload.items():
            if not isinstance(name, str) or not name.strip():
                raise RegistryError("Capability names must be non-empty text.")
            try:
                entry_payload = _parse_dict(entry, f"capabilities.{name}")
                _require_exact_keys(entry_payload, {"policy"}, {"worker_profile"})
                capability = Capability.from_dict(
                    {
                        "name": name,
                        "policy": entry_payload["policy"],
                        "worker_profile": entry_payload.get("worker_profile"),
                    }
                )
                self._validate_capability(capability)
            except ContractError as exc:
                raise RegistryError(f"Capability '{name}' is invalid: {exc}") from exc
            capabilities.append(capability)

        return tuple(capabilities)

    def _validate_capability(self, capability: Capability) -> None:
        policy = capability.policy
        if policy.execution_kind is ExecutionKind.WORKER:
            if capability.worker_profile is None:
                raise RegistryError(
                    f"Capability '{capability.name}' must declare a worker_profile."
                )
        elif capability.worker_profile is not None:
            raise RegistryError(
                f"Capability '{capability.name}' must not declare a worker_profile "
                f"for execution kind '{policy.execution_kind.value}'."
            )

        if policy.min_independent_tasks > 0:
            if policy.execution_kind is not ExecutionKind.HOST_ACTION:
                raise RegistryError(
                    f"Capability '{capability.name}' uses min_independent_tasks but is "
                    f"not a host_action capability."
                )
            if policy.reference_requirement is ReferenceRequirement.REQUIRED:
                raise RegistryError(
                    f"Capability '{capability.name}' must not require references when "
                    f"min_independent_tasks is configured."
                )

        _validate_policy_bounds(capability.name, policy.operations)
        _validate_threshold("line_threshold", capability.name, policy.line_threshold)
        _validate_threshold("file_threshold", capability.name, policy.file_threshold)
        _validate_threshold("token_threshold", capability.name, policy.token_threshold)


def _require_exact_keys(
    payload: dict[str, Any],
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    optional = optional or set()
    missing = required - payload.keys()
    unknown = payload.keys() - required - optional
    if missing:
        raise RegistryError(
            f"Missing required fields: {', '.join(sorted(missing))}"
        )
    if unknown:
        raise RegistryError(f"Unknown fields: {', '.join(sorted(unknown))}")


def _parse_dict(payload: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise RegistryError(f"Field '{field_name}' must be a JSON object.")
    return payload


def _parse_non_negative_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RegistryError(f"Field '{field_name}' must be an integer.")
    if value < 0:
        raise RegistryError(f"Field '{field_name}' must be non-negative.")
    return value


def _validate_threshold(field_name: str, capability_name: str, value: int) -> None:
    if value < 0:
        raise RegistryError(
            f"Capability '{capability_name}' has negative {field_name}."
        )


def _validate_policy_bounds(capability_name: str, operations: Iterable[Operation]) -> None:
    operations = tuple(operations)
    if not operations:
        raise RegistryError(f"Capability '{capability_name}' must declare operations.")
    if len(set(operations)) != len(operations):
        raise RegistryError(
            f"Capability '{capability_name}' must not repeat operations."
        )


__all__ = [
    "CapabilityRegistry",
    "DEFAULT_CAPABILITIES_PATH",
    "RegistryError",
]
