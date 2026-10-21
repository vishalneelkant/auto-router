from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .cache import CacheError, RouterCache
from .compat import env_value
from .context import CollectedContext, ContextCollector, collect_context
from .contracts import (
    SCHEMA_VERSION,
    Capability,
    ContractError,
    ExecutionKind,
    FallbackResult,
    HostActionResult,
    Operation,
    Risk,
    RouteDecision,
    RouteRequest,
    RoutingContext,
    WorkerResult,
)
from .policy import DeterministicPolicyRouter, PolicyRoutingError
from .registry import CapabilityRegistry
from .telemetry import (
    record_cache_event,
    record_retry_event,
    record_route_attempt,
    record_route_result,
    record_validation_event,
    telemetry_path,
)
from .validation import OutputValidationError, parse_worker_output

try:
    from workers import claude_backend, resolver
except ImportError:  # pragma: no cover - defensive fallback for direct execution
    import resolver  # type: ignore[no-redef]
    import claude_backend  # type: ignore[no-redef]


JsonMapping = Mapping[str, Any]
DEFAULT_WORKER_CONCURRENCY = 8
WorkerExecutor = Callable[
    [RouteRequest, RouteDecision, str, int],
    tuple[str, str] | tuple[str, str, Mapping[str, int]],
]


class DispatchInputError(ValueError):
    """Raised when CLI or JSON input cannot be converted into a request."""


class DispatchConfigurationError(RuntimeError):
    """Raised when the router cannot be configured safely."""


@dataclass(frozen=True, slots=True)
class DispatchedPayload:
    """Structured execution output used by the CLI."""

    kind: str
    payload: dict[str, Any]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="auto-router")
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command in ("route", "execute"):
        command_parser = subparsers.add_parser(command)
        _add_request_arguments(command_parser)

    subparsers.add_parser("report", add_help=False)

    return parser


def _add_request_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--request-file")
    parser.add_argument("--request-id")
    parser.add_argument("--operation")
    parser.add_argument("--intent")
    parser.add_argument("--question")
    parser.add_argument("--expected-output")
    parser.add_argument("--risk")
    parser.add_argument("--paths", nargs="*")
    parser.add_argument("--references", nargs="*")
    parser.add_argument("--independent-task-count", type=int)
    parser.add_argument("--independent-task", action="append", dest="independent_tasks")
    parser.add_argument("--context-usage", type=float, dest="context_usage_percent")
    parser.add_argument("--context-usage-percent", type=float, dest="context_usage_percent")
    parser.add_argument("--repository")
    parser.add_argument("--cwd")
    parser.add_argument("--branch")
    parser.add_argument("--capabilities-path")
    parser.add_argument("--worker-backend")


def load_request_payload(
    *,
    request_file: str | None,
    allow_stdin: bool = True,
    stdin: Any = sys.stdin,
) -> dict[str, Any] | None:
    if request_file is not None:
        if request_file == "-":
            raw = stdin.read()
        else:
            raw = Path(request_file).read_text(encoding="utf-8")
    elif allow_stdin and not stdin.isatty():
        raw = stdin.read()
    else:
        return None

    if not raw.strip():
        raise DispatchInputError("Request input is empty.")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DispatchInputError(f"Request input is not valid JSON: {exc.msg}") from exc

    if not isinstance(payload, dict):
        raise DispatchInputError("Request input must be a JSON object.")
    return payload


def build_request_from_cli(namespace: argparse.Namespace) -> RouteRequest:
    has_convenience_args = any(
        getattr(namespace, name, None) is not None
        for name in (
            "operation",
            "intent",
            "question",
            "expected_output",
            "risk",
            "paths",
            "references",
            "independent_task_count",
            "independent_tasks",
            "context_usage_percent",
            "repository",
            "cwd",
            "branch",
            "worker_backend",
        )
    )
    payload = load_request_payload(
        request_file=namespace.request_file,
        allow_stdin=not has_convenience_args,
    )
    if payload is not None:
        request = _request_from_mapping(payload, namespace=namespace)
        return request

    return _request_from_convenience_args(namespace)


def _request_from_mapping(
    payload: dict[str, Any],
    *,
    namespace: argparse.Namespace,
) -> RouteRequest:
    if _looks_like_route_request(payload):
        try:
            request = RouteRequest.from_dict(payload)
        except ContractError as exc:
            raise DispatchInputError(str(exc)) from exc
        overrides = _convenience_overrides(namespace)
        if overrides:
            return _apply_convenience_overrides(request, overrides)
        return request

    is_copilot_pre_tool_event = "toolName" in payload or "toolArgs" in payload
    is_claude_pre_tool_event = "tool_name" in payload or "tool_input" in payload
    if is_copilot_pre_tool_event:
        merged_payload = _pre_tool_event_to_request_mapping(payload)
    elif is_claude_pre_tool_event:
        merged_payload = _claude_pre_tool_event_to_request_mapping(payload)
    else:
        merged_payload = dict(payload)
    merged_payload.update(_convenience_overrides(namespace))
    if (is_copilot_pre_tool_event or is_claude_pre_tool_event) and _coalesce_text(
        merged_payload.get("intent"),
        merged_payload.get("question"),
    ) is None:
        raise DispatchInputError(
            "PreToolUse view/Read events require a task-specific question; "
            "pass it with --question."
        )
    return _request_from_convenience_mapping(merged_payload, namespace=namespace)


def _pre_tool_event_to_request_mapping(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    if payload.get("toolName") != "view":
        raise DispatchInputError(
            "Only preToolUse events for the 'view' tool can be routed."
        )

    tool_args = payload.get("toolArgs")
    if isinstance(tool_args, str):
        if not tool_args.strip():
            raise DispatchInputError("PreToolUse toolArgs must not be empty.")
        try:
            tool_args = json.loads(tool_args)
        except json.JSONDecodeError as exc:
            raise DispatchInputError(
                f"PreToolUse toolArgs is not valid JSON: {exc.msg}"
            ) from exc

    if not isinstance(tool_args, dict):
        raise DispatchInputError(
            "PreToolUse toolArgs must be a JSON object or JSON string."
        )

    path = next(
        (
            value
            for key in ("path", "filePath", "file_path")
            if isinstance((value := tool_args.get(key)), str) and value.strip()
        ),
        None,
    )
    if path is None:
        raise DispatchInputError(
            "PreToolUse view events must include a file path in toolArgs."
        )

    request_mapping: dict[str, Any] = {
        "operation": Operation.READ.value,
        "risk": Risk.LOW.value,
        "expected_output": "summary",
        "paths": [path],
        "worker_backend": "copilot_cli",
    }
    for key in ("question", "intent", "cwd", "repository", "branch"):
        if key in payload:
            request_mapping[key] = payload[key]
    return request_mapping


def _claude_pre_tool_event_to_request_mapping(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    if payload.get("tool_name") != "Read":
        raise DispatchInputError(
            "Only Claude Code PreToolUse events for the 'Read' tool can be routed."
        )

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, Mapping):
        raise DispatchInputError(
            "Claude Code Read events must include a tool_input object."
        )

    path = tool_input.get("file_path")
    if not isinstance(path, str) or not path.strip():
        raise DispatchInputError(
            "Claude Code Read events must include a file_path in tool_input."
        )

    request_mapping: dict[str, Any] = {
        "operation": Operation.READ.value,
        "risk": Risk.LOW.value,
        "expected_output": "summary",
        "paths": [path],
        "worker_backend": "claude_code_cli",
    }
    for key in ("question", "intent", "cwd", "repository", "branch"):
        if key in payload:
            request_mapping[key] = payload[key]
    return request_mapping


def _looks_like_route_request(payload: Mapping[str, Any]) -> bool:
    required = {"schema_version", "request_id", "operation", "risk", "context", "references", "payload"}
    return required.issubset(payload.keys())


def _request_from_convenience_args(namespace: argparse.Namespace) -> RouteRequest:
    data = _namespace_to_mapping(namespace)
    return _request_from_convenience_mapping(data, namespace=namespace)


def _request_from_convenience_mapping(
    data: Mapping[str, Any],
    *,
    namespace: argparse.Namespace,
) -> RouteRequest:
    try:
        operation = _parse_operation(
            data.get("operation") or data.get("op") or data.get("command")
        )
        risk = _parse_risk(data.get("risk", "low"))
    except DispatchInputError:
        raise

    intent = _coalesce_text(data.get("intent"), data.get("question"))
    expected_output = _coalesce_text(data.get("expected_output"))
    references = _normalize_strings(data.get("references"))
    independent_tasks = _normalize_tasks(data.get("independent_tasks"))
    paths = _normalize_paths(data.get("paths"), data.get("cwd"))
    repository = _coalesce_text(data.get("repository"))
    cwd = _coalesce_text(data.get("cwd"))
    branch = _coalesce_text(data.get("branch"))
    context_usage_percent = _parse_optional_float(
        data.get("context_usage_percent"),
        data.get("context_usage"),
    )
    independent_task_count = _parse_optional_int(
        data.get("independent_task_count"),
        len(independent_tasks) if independent_tasks else None,
    )
    if independent_task_count is None:
        independent_task_count = 0

    try:
        collected = collect_context(
            paths,
            repository=repository,
            cwd=cwd,
            branch=branch,
            references=references,
            independent_tasks=independent_tasks,
            independent_task_count=independent_task_count,
            context_usage_percent=context_usage_percent,
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        raise DispatchInputError(str(exc)) from exc

    payload = {
        "paths": [file.path for file in collected.files],
        "references": list(references),
    }
    if independent_tasks:
        payload["independent_tasks"] = list(independent_tasks)
    if intent is not None:
        payload["intent"] = intent
    if expected_output is not None:
        payload["expected_output"] = expected_output
    if data.get("question") is not None:
        payload["question"] = data.get("question")
    worker_backend = _coalesce_text(data.get("worker_backend"))
    if worker_backend is not None:
        payload["worker_backend"] = worker_backend
    if context_usage_percent is not None:
        payload["context_usage_percent"] = context_usage_percent

    return RouteRequest(
        schema_version=SCHEMA_VERSION,
        request_id=_coalesce_text(data.get("request_id")) or uuid.uuid4().hex,
        operation=operation,
        risk=risk,
        context=collected.routing_context,
        references=tuple(references),
        payload=_normalize_json_object(payload),
        intent=intent,
        expected_output=expected_output,
    )


def _namespace_to_mapping(namespace: argparse.Namespace) -> dict[str, Any]:
    return {key: value for key, value in vars(namespace).items() if value is not None}


def _convenience_overrides(namespace: argparse.Namespace) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    if namespace.operation is not None:
        overrides["operation"] = namespace.operation
    if namespace.risk is not None:
        overrides["risk"] = namespace.risk
    if namespace.intent is not None:
        overrides["intent"] = namespace.intent
    if namespace.question is not None:
        overrides["question"] = namespace.question
    if namespace.expected_output is not None:
        overrides["expected_output"] = namespace.expected_output
    if namespace.paths is not None:
        overrides["paths"] = namespace.paths
    if namespace.references is not None:
        overrides["references"] = namespace.references
    if namespace.independent_task_count is not None:
        overrides["independent_task_count"] = namespace.independent_task_count
    if namespace.independent_tasks is not None:
        overrides["independent_tasks"] = namespace.independent_tasks
    if namespace.context_usage_percent is not None:
        overrides["context_usage_percent"] = namespace.context_usage_percent
    if namespace.repository is not None:
        overrides["repository"] = namespace.repository
    if namespace.cwd is not None:
        overrides["cwd"] = namespace.cwd
    if namespace.branch is not None:
        overrides["branch"] = namespace.branch
    if namespace.worker_backend is not None:
        overrides["worker_backend"] = namespace.worker_backend
    return overrides


def _apply_convenience_overrides(
    request: RouteRequest,
    overrides: Mapping[str, Any],
) -> RouteRequest:
    payload = dict(request.payload)
    if "paths" in overrides:
        payload["paths"] = _normalize_strings(overrides.get("paths"))
    if "worker_backend" in overrides:
        payload["worker_backend"] = overrides["worker_backend"]
    references = request.references
    if "references" in overrides:
        references = _normalize_strings(overrides.get("references"))
        payload["references"] = list(references)

    intent = _coalesce_text(overrides.get("intent"), overrides.get("question"), request.intent)
    expected_output = _coalesce_text(
        overrides.get("expected_output"),
        request.expected_output,
    )
    if intent is not None:
        payload["intent"] = intent
        payload["question"] = intent
    if expected_output is not None:
        payload["expected_output"] = expected_output

    context = request.context
    context_keys = {
        "paths",
        "references",
        "independent_task_count",
        "independent_tasks",
        "context_usage_percent",
        "repository",
        "cwd",
        "branch",
    }
    if context_keys.intersection(overrides):
        paths = _normalize_paths(
            overrides.get("paths", payload.get("paths", ())),
            overrides.get("cwd", request.context.cwd),
        )
        independent_tasks = _normalize_tasks(
            overrides.get(
                "independent_tasks",
                payload.get("independent_tasks", ()),
            )
        )
        independent_task_count = _parse_optional_int(
            overrides.get("independent_task_count"),
            len(independent_tasks) if independent_tasks else None,
            request.context.independent_task_count,
        )
        context_usage_percent = _parse_optional_float(
            overrides.get("context_usage_percent"),
            (
                request.context.context_usage_percent
                if request.context.explicit_context_usage
                else None
            ),
        )
        collected = collect_context(
            paths,
            repository=_coalesce_text(
                overrides.get("repository"),
                request.context.repository,
            ),
            cwd=_coalesce_text(overrides.get("cwd"), request.context.cwd),
            branch=_coalesce_text(overrides.get("branch"), request.context.branch),
            references=references,
            independent_tasks=independent_tasks,
            independent_task_count=independent_task_count,
            context_usage_percent=context_usage_percent,
        )
        context = collected.routing_context
        payload["paths"] = [file.path for file in collected.files]
        if independent_tasks:
            payload["independent_tasks"] = list(independent_tasks)

    return RouteRequest(
        schema_version=request.schema_version,
        request_id=request.request_id,
        operation=_parse_operation(overrides["operation"]) if "operation" in overrides else request.operation,
        risk=_parse_risk(overrides["risk"]) if "risk" in overrides else request.risk,
        context=(
            context
            if context_keys.intersection(overrides)
            else _replace_context_references(request.context, len(references))
        ),
        references=tuple(references),
        payload=payload,
        intent=intent,
        expected_output=expected_output,
    )


def _replace_context_references(context: RoutingContext, reference_count: int) -> RoutingContext:
    return RoutingContext(
        repository=context.repository,
        cwd=context.cwd,
        branch=context.branch,
        file_count=context.file_count,
        line_count=context.line_count,
        token_count=context.token_count,
        total_bytes=context.total_bytes,
        estimated_context_tokens=context.estimated_context_tokens,
        context_usage_percent=context.context_usage_percent,
        independent_task_count=context.independent_task_count,
        has_reference_pattern=context.has_reference_pattern,
        contains_binary=context.contains_binary,
        contains_sensitive_paths=context.contains_sensitive_paths,
        explicit_context_usage=context.explicit_context_usage,
        reference_count=reference_count,
        has_uncommitted_changes=context.has_uncommitted_changes,
        has_untracked_files=context.has_untracked_files,
    )


def _parse_operation(value: Any) -> Operation:
    if isinstance(value, Operation):
        return value
    if not isinstance(value, str) or not value.strip():
        raise DispatchInputError("operation is required.")
    try:
        return Operation(value)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in Operation)
        raise DispatchInputError(
            f"operation must be one of: {allowed}"
        ) from exc


def _parse_risk(value: Any) -> Risk:
    if isinstance(value, Risk):
        return value
    if not isinstance(value, str) or not value.strip():
        raise DispatchInputError("risk is required.")
    try:
        return Risk(value)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in Risk)
        raise DispatchInputError(f"risk must be one of: {allowed}") from exc


def _coalesce_text(*values: Any) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value
    return None


def _parse_optional_float(*values: Any) -> float | None:
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DispatchInputError("context usage must be numeric.")
        return float(value)
    return None


def _parse_optional_int(*values: Any) -> int | None:
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise DispatchInputError("independent task count must be an integer.")
        if value < 0:
            raise DispatchInputError("independent task count must be non-negative.")
        return value
    return None


def _normalize_strings(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, Sequence):
        raise DispatchInputError("Expected a list of strings.")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise DispatchInputError("Expected a list of non-empty strings.")
        result.append(item)
    return tuple(result)


def _normalize_tasks(value: Any) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if not isinstance(value, Sequence):
        raise DispatchInputError("independent_tasks must be a sequence.")
    tasks: list[Any] = []
    for item in value:
        if isinstance(item, (str, int, float, bool)) or item is None:
            tasks.append(item)
        elif isinstance(item, Mapping):
            tasks.append(_normalize_json_object(item))
        else:
            tasks.append(str(item))
    return tuple(tasks)


def _normalize_paths(value: Any, cwd: Any = None) -> tuple[str | Path, ...]:
    if value is None:
        return ()
    paths = value if isinstance(value, Sequence) and not isinstance(value, str) else (value,)
    normalized: list[str | Path] = []
    base = Path(cwd).expanduser() if isinstance(cwd, str) and cwd.strip() else None
    for item in paths:
        if not isinstance(item, str) or not item.strip():
            raise DispatchInputError("paths must be a list of non-empty strings.")
        path = Path(item).expanduser()
        if not path.is_absolute() and base is not None:
            path = base / path
        normalized.append(path)
    return tuple(normalized)


def _normalize_json_object(value: Mapping[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key, item in value.items():
        if isinstance(item, Mapping):
            normalized[str(key)] = _normalize_json_object(item)
        elif isinstance(item, list):
            normalized[str(key)] = [
                _normalize_json_object(entry) if isinstance(entry, Mapping) else entry
                for entry in item
            ]
        else:
            normalized[str(key)] = item
    return normalized


def _safe_json_dumps(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class RouterDispatcher:
    """Deterministic routing plus execution for the router CLI."""

    def __init__(
        self,
        *,
        registry: CapabilityRegistry | None = None,
        cache: RouterCache | None = None,
        worker_executor: WorkerExecutor | None = None,
        subprocess_runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        resolver_module: Any = resolver,
        claude_backend_module: Any = claude_backend,
        telemetry_destination: Path | str | None = None,
    ) -> None:
        self._registry = registry or CapabilityRegistry.from_default()
        self._policy = DeterministicPolicyRouter(self._registry)
        self._cache = cache or RouterCache.from_env()
        self._worker_executor = worker_executor or self._default_worker_executor
        self._subprocess_runner = subprocess_runner
        self._resolver = resolver_module
        self._claude_backend = claude_backend_module
        self._telemetry_destination = (
            Path(telemetry_destination).expanduser()
            if telemetry_destination is not None
            else telemetry_path()
        )

    @property
    def registry(self) -> CapabilityRegistry:
        return self._registry

    @property
    def cache(self) -> RouterCache:
        return self._cache

    def route(self, request: RouteRequest) -> RouteDecision:
        return self._policy.route(request)

    def execute(self, request: RouteRequest) -> WorkerResult | HostActionResult | FallbackResult:
        started_at = _utc_now()
        decision = self.route(request)
        record_route_attempt(
            destination=self._telemetry_destination,
            request_id=request.request_id,
            operation=request.operation.value,
            risk=request.risk.value,
            route=decision.capability.name,
            route_status=decision.execution_kind.value,
        )

        if decision.execution_kind is ExecutionKind.FALLBACK:
            result = self._build_fallback_result(request, decision, reason=decision.reason)
            self._record_route_result(
                request=request,
                decision=decision,
                result_kind="fallback",
                started_at=started_at,
                success=True,
                fallback_used=True,
            )
            return result

        if decision.execution_kind is ExecutionKind.HOST_ACTION:
            result = self._execute_host_action(request, decision)
            is_graph_action = decision.capability.name == "knowledge-graph"
            self._record_route_result(
                request=request,
                decision=decision,
                result_kind="host_action",
                started_at=started_at,
                success=True,
                fallback_used=False,
                host_tool_family="code-review-graph" if is_graph_action else None,
                fallback_available=is_graph_action,
                embedded_fallback_capability=(
                    "primary-model-fallback" if is_graph_action else None
                ),
                embedded_fallback_trigger=(
                    "host_tool_unavailable" if is_graph_action else None
                ),
            )
            return result

        if decision.execution_kind is ExecutionKind.WORKER:
            result = self._execute_worker(request, decision, started_at=started_at)
            return result

        raise DispatchConfigurationError(
            f"Unsupported execution kind: {decision.execution_kind.value}"
        )

    def _record_route_result(
        self,
        *,
        request: RouteRequest,
        decision: RouteDecision,
        result_kind: str,
        started_at: dt.datetime,
        success: bool,
        fallback_used: bool,
        cache_hit: bool | None = None,
        validation_failed: bool | None = None,
        retry_count: int = 0,
        model: str | None = None,
        estimated_source_tokens: int | None = None,
        worker_input_tokens: int | None = None,
        worker_output_tokens: int | None = None,
        returned_summary_tokens: int | None = None,
        host_tool_family: str | None = None,
        fallback_available: bool | None = None,
        embedded_fallback_capability: str | None = None,
        embedded_fallback_trigger: str | None = None,
    ) -> None:
        duration_ms = int((_utc_now() - started_at).total_seconds() * 1000)
        record_route_result(
            destination=self._telemetry_destination,
            operation=request.operation.value,
            profile=decision.capability.worker_profile,
            model=model,
            route=decision.capability.name,
            route_status=result_kind,
            success=success,
            fallback_used=fallback_used,
            cache_hit=cache_hit,
            validation_failed=validation_failed,
            retry_count=retry_count,
            duration_ms=duration_ms,
            request_id=request.request_id,
            output_schema=decision.result_schema,
            estimated_source_tokens=estimated_source_tokens,
            worker_input_tokens=worker_input_tokens,
            worker_output_tokens=worker_output_tokens,
            returned_summary_tokens=returned_summary_tokens,
            host_tool_family=host_tool_family,
            fallback_available=fallback_available,
            embedded_fallback_capability=embedded_fallback_capability,
            embedded_fallback_trigger=embedded_fallback_trigger,
        )
        if (
            result_kind == "worker"
            and success
            and estimated_source_tokens is not None
            and worker_input_tokens is not None
            and worker_output_tokens is not None
        ):
            self._record_worker_metrics(
                request=request,
                decision=decision,
                model=model,
                cache_hit=cache_hit,
                estimated_source_tokens=estimated_source_tokens,
                worker_input_tokens=worker_input_tokens,
                worker_output_tokens=worker_output_tokens,
                returned_summary_tokens=returned_summary_tokens,
            )

    def _record_worker_metrics(
        self,
        *,
        request: RouteRequest,
        decision: RouteDecision,
        model: str | None,
        cache_hit: bool | None,
        estimated_source_tokens: int,
        worker_input_tokens: int,
        worker_output_tokens: int,
        returned_summary_tokens: int | None,
    ) -> None:
        """Append a metrics.jsonl event so router_gain.py reflects worker routes.

        This mirrors the event schema workers/resolver.py writes when invoked
        directly, so both entry points (the dispatcher's in-process worker
        execution and a standalone resolver.py call) feed the same report.
        """
        summary_tokens = (
            returned_summary_tokens
            if returned_summary_tokens is not None
            else worker_output_tokens
        )
        primary_saved = max(estimated_source_tokens - summary_tokens, 0)
        end_to_end_tokens = worker_input_tokens + worker_output_tokens + summary_tokens
        net_tokens_saved = estimated_source_tokens - end_to_end_tokens
        record_metrics = getattr(self._resolver, "record_metrics", None)
        if record_metrics is None:
            return
        try:
            record_metrics({
                "timestamp": _utc_now().isoformat(),
                "operation": request.operation.value,
                "profile": decision.capability.worker_profile or decision.capability.name,
                "model": model,
                "cache_hit": bool(cache_hit),
                "estimated_source_tokens": estimated_source_tokens,
                "worker_input_tokens": worker_input_tokens,
                "worker_output_tokens": worker_output_tokens,
                "returned_summary_tokens": summary_tokens,
                "estimated_primary_tokens_saved": primary_saved,
                "estimated_primary_savings_percent": (
                    round(primary_saved / estimated_source_tokens * 100, 2)
                    if estimated_source_tokens
                    else 0
                ),
                "estimated_end_to_end_tokens": end_to_end_tokens,
                "estimated_net_tokens_saved": net_tokens_saved,
                "estimated_total_token_change": -net_tokens_saved,
            })
        except Exception as exc:  # pragma: no cover - metrics must never break routing
            print(f"[auto-router: metrics unavailable: {exc}]", file=sys.stderr)

    def _execute_host_action(
        self,
        request: RouteRequest,
        decision: RouteDecision,
    ) -> HostActionResult:
        if decision.capability.name == "knowledge-graph":
            payload = self._knowledge_graph_payload(request, decision)
            return HostActionResult(
                schema_version=decision.schema_version,
                request_id=request.request_id,
                capability=decision.capability.name,
                execution_kind=ExecutionKind.HOST_ACTION,
                output_schema=decision.result_schema,
                summary=decision.reason,
                references=request.references,
                payload=payload,
            )

        if decision.capability.name == "parallel-agents":
            payload = self._parallel_payload(request, decision)
            return HostActionResult(
                schema_version=decision.schema_version,
                request_id=request.request_id,
                capability=decision.capability.name,
                execution_kind=ExecutionKind.HOST_ACTION,
                output_schema=decision.result_schema,
                summary=decision.reason,
                references=request.references,
                payload=payload,
            )

        return HostActionResult(
            schema_version=decision.schema_version,
            request_id=request.request_id,
            capability=decision.capability.name,
            execution_kind=ExecutionKind.HOST_ACTION,
            output_schema=decision.result_schema,
            summary=decision.reason,
            references=request.references,
            payload={
                "action_kind": "host_action",
                "guidance": "Handle this capability in the parent process.",
                "route": decision.to_dict(),
            },
        )

    def _knowledge_graph_payload(
        self,
        request: RouteRequest,
        decision: RouteDecision,
    ) -> dict[str, Any]:
        query = _coalesce_text(request.intent, request.expected_output, request.payload.get("question"), request.payload.get("query"))
        paths = self._payload_paths(request)
        operations: list[dict[str, Any]] = [
            {
                "tool": "code-review-graph-detect_changes_tool",
                "arguments": {
                    "repo_root": request.context.cwd or request.context.repository,
                    "changed_files": paths or None,
                    "detail_level": "minimal",
                    "include_source": False,
                    "max_depth": 2,
                },
                "reason": "Build the structural impact picture from the selected files.",
            },
            {
                "tool": "code-review-graph-query_graph_tool",
                "arguments": {
                    "pattern": "file_summary",
                    "target": paths[0] if paths else query or request.operation.value,
                    "detail_level": "minimal",
                    "repo_root": request.context.cwd or request.context.repository,
                },
                "reason": "Trace the code relationships implied by the request.",
            },
        ]

        if request.operation in {Operation.REVIEW, Operation.ARCHITECTURE, Operation.ANALYSIS}:
            operations.append(
                {
                    "tool": "code-review-graph-get_review_context_tool",
                    "arguments": {
                        "base": "HEAD~1",
                        "changed_files": paths or None,
                        "detail_level": "minimal",
                        "include_source": False,
                        "max_depth": 2,
                        "repo_root": request.context.cwd or request.context.repository,
                    },
                    "reason": "Return a compact review context before synthesis.",
                }
            )

        return {
            "action_kind": "knowledge_graph",
            "tool_family": "code-review-graph",
            "availability": {
                "mode": "optimistic",
                "on_unavailable": "use_fallback",
                "unavailable_conditions": [
                    "tool_family_absent",
                    "unknown_tool",
                    "mcp_unavailable",
                ],
            },
            "query": query,
            "paths": paths,
            "references": list(request.references),
            "suggested_operations": operations,
            "fallback": self._knowledge_graph_fallback_payload(
                request,
                query=query,
                paths=paths,
            ),
            "execution_guidance": (
                "If code-review-graph tools are available, run the suggested operations "
                "in order and summarize the structure and blast radius. If the tool "
                "family is absent or unavailable, do not wait or retry the router; use "
                "the embedded fallback immediately."
            ),
            "route": decision.to_dict(),
        }

    def _knowledge_graph_fallback_payload(
        self,
        request: RouteRequest,
        *,
        query: str | None,
        paths: Sequence[str],
    ) -> dict[str, Any]:
        return {
            "execution_kind": ExecutionKind.FALLBACK.value,
            "capability": "primary-model-fallback",
            "reason_code": "knowledge_graph_unavailable",
            "reason": (
                "Continue in the primary agent because code-review-graph is not "
                "available in the parent session."
            ),
            "operation": request.operation.value,
            "risk": request.risk.value,
            "query": query,
            "paths": list(paths),
            "references": list(request.references),
            "guidance": [
                "Use available code-intelligence or symbol tools first.",
                "Otherwise use bounded file matching and targeted text searches.",
                "Read only the source ranges needed to verify relationships.",
                "Perform architecture, impact, or review synthesis in the primary agent.",
            ],
        }

    def _parallel_payload(
        self,
        request: RouteRequest,
        decision: RouteDecision,
    ) -> dict[str, Any]:
        tasks = self._payload_independent_tasks(request)
        if not tasks:
            tasks = [
                {
                    "task_id": index + 1,
                    "instruction": (
                        f"Work independently on {request.intent or request.operation.value} "
                        f"for part {index + 1}."
                    ),
                    "paths": self._payload_paths(request),
                    "references": list(request.references),
                }
                for index in range(max(request.context.independent_task_count, 2))
            ]

        return {
            "action_kind": "parallel",
            "requested_task_count": request.context.independent_task_count,
            "independent_tasks": tasks,
            "execution_guidance": (
                "Spin up one agent per independent task, keep each task bounded, and "
                "merge the results only after each task reports back."
            ),
            "route": decision.to_dict(),
        }

    def _execute_worker(
        self,
        request: RouteRequest,
        decision: RouteDecision,
        *,
        started_at: dt.datetime,
    ) -> WorkerResult | FallbackResult:
        try:
            worker_context = self._collect_worker_context(request)
        except DispatchInputError as exc:
            result = self._build_fallback_result(
                request,
                decision,
                reason=str(exc),
                error_code="invalid_worker_context",
            )
            self._record_route_result(
                request=request,
                decision=decision,
                result_kind="fallback",
                started_at=started_at,
                success=True,
                fallback_used=True,
                validation_failed=True,
            )
            return result

        content_hashes = self._worker_content_hashes(request, worker_context)
        repository_identity = {
            "repository": request.context.repository,
            "cwd": request.context.cwd,
            "branch": request.context.branch,
        }
        request_metadata = self._worker_cache_metadata(request, decision, worker_context)
        cache_hit = False

        try:
            cached = self._cache.lookup(
                schema_version=SCHEMA_VERSION,
                capability_version=2,
                request_metadata=request_metadata,
                repository_identity=repository_identity,
                commit_marker=request.context.branch,
                content_hashes=content_hashes,
                sensitive=self._is_cache_sensitive(request, worker_context),
            )
        except CacheError as exc:
            raise DispatchConfigurationError(str(exc)) from exc

        if cached is not None:
            cache_hit = True
            record_cache_event(
                destination=self._telemetry_destination,
                cache_hit=True,
                cache_state=cached.metadata.cache_state,
                cache_key=cached.metadata.cache_key,
                cache_age_seconds=cached.metadata.age_seconds,
                cache_ttl_remaining_seconds=cached.metadata.ttl_remaining_seconds,
                cache_size_bytes=cached.metadata.size_bytes,
            )
            result = self._build_worker_result(request, decision, cached.value, model=None, cache_hit=True)
            self._record_route_result(
                request=request,
                decision=decision,
                result_kind="worker",
                started_at=started_at,
                success=True,
                fallback_used=False,
                cache_hit=True,
                estimated_source_tokens=worker_context.routing_context.token_count,
                worker_input_tokens=0,
                worker_output_tokens=0,
                returned_summary_tokens=_approximate_tokens(result.summary),
            )
            return result

        prompt = self._build_worker_message(request, decision, worker_context)
        timeout_seconds = self._worker_timeout_seconds(decision.capability)

        try:
            worker_execution = self._worker_executor(
                request,
                decision,
                prompt,
                timeout_seconds,
            )
            raw_output, model_name = worker_execution[:2]
            worker_metrics = (
                worker_execution[2]
                if len(worker_execution) == 3
                else {
                    "worker_input_tokens": _approximate_tokens(prompt),
                    "worker_output_tokens": _approximate_tokens(raw_output),
                }
            )
        except (subprocess.TimeoutExpired, TimeoutError) as exc:
            result = self._build_fallback_result(
                request,
                decision,
                reason=f"Worker execution timed out: {exc}",
                error_code="worker_timeout",
            )
            self._record_route_result(
                request=request,
                decision=decision,
                result_kind="fallback",
                started_at=started_at,
                success=True,
                fallback_used=True,
                validation_failed=True,
            )
            return result
        except Exception as exc:
            result = self._build_fallback_result(
                request,
                decision,
                reason=f"Worker execution failed: {exc}",
                error_code="worker_failure",
            )
            self._record_route_result(
                request=request,
                decision=decision,
                result_kind="fallback",
                started_at=started_at,
                success=True,
                fallback_used=True,
                validation_failed=True,
            )
            return result

        try:
            parsed = parse_worker_output(
                raw_output,
                decision.result_schema,
                self._worker_output_limit(decision.capability),
            )
        except OutputValidationError as exc:
            record_validation_event(
                destination=self._telemetry_destination,
                validation_failed=True,
                validation_status="failed",
                validation_kind=decision.result_schema,
                error_code=type(exc).__name__,
                request_id=request.request_id,
            )
            result = self._build_fallback_result(
                request,
                decision,
                reason=f"Worker output validation failed: {exc}",
                error_code="validation_failed",
            )
            self._record_route_result(
                request=request,
                decision=decision,
                result_kind="fallback",
                started_at=started_at,
                success=True,
                fallback_used=True,
                validation_failed=True,
            )
            return result

        record_validation_event(
            destination=self._telemetry_destination,
            validation_failed=False,
            validation_status="passed",
            validation_kind=decision.result_schema,
            request_id=request.request_id,
        )

        try:
            cached_metadata = self._cache.store(
                parsed,
                schema_version=SCHEMA_VERSION,
                capability_version=2,
                request_metadata=request_metadata,
                repository_identity=repository_identity,
                commit_marker=request.context.branch,
                content_hashes=content_hashes,
                sensitive=self._is_cache_sensitive(request, worker_context),
            )
        except CacheError as exc:
            raise DispatchConfigurationError(str(exc)) from exc

        if cached_metadata is not None:
            record_cache_event(
                destination=self._telemetry_destination,
                cache_hit=False,
                cache_state=cached_metadata.cache_state,
                cache_key=cached_metadata.cache_key,
                cache_age_seconds=cached_metadata.age_seconds,
                cache_ttl_remaining_seconds=cached_metadata.ttl_remaining_seconds,
                cache_size_bytes=cached_metadata.size_bytes,
            )

        result = self._build_worker_result(
            request,
            decision,
            parsed,
            model=model_name,
            cache_hit=False,
        )
        self._record_route_result(
            request=request,
            decision=decision,
            result_kind="worker",
            started_at=started_at,
            success=True,
            fallback_used=False,
            cache_hit=False,
            model=model_name,
            estimated_source_tokens=worker_context.routing_context.token_count,
            worker_input_tokens=worker_metrics["worker_input_tokens"],
            worker_output_tokens=worker_metrics["worker_output_tokens"],
            returned_summary_tokens=_approximate_tokens(result.summary),
        )
        return result

    def _build_worker_result(
        self,
        request: RouteRequest,
        decision: RouteDecision,
        parsed: Mapping[str, Any],
        *,
        model: str | None,
        cache_hit: bool,
    ) -> WorkerResult:
        if decision.result_schema == "summary":
            summary = str(parsed.get("summary", "")).strip()
            references = tuple(str(reference) for reference in parsed.get("references", ()))
            payload = {
                "worker_output": _normalize_json_object(parsed),
                "model": model,
                "cache_hit": cache_hit,
                "request": decision.to_dict(),
            }
        else:
            content = str(parsed.get("content", "")).strip()
            target = parsed.get("target")
            summary = (
                f"Candidate code generated for {target}"
                if isinstance(target, str) and target.strip()
                else f"Candidate code generated for {decision.capability.name}"
            )
            references = request.references
            payload = {
                "worker_output": _normalize_json_object(parsed),
                "model": model,
                "cache_hit": cache_hit,
                "request": decision.to_dict(),
                "content_length": len(content),
            }

        return WorkerResult(
            schema_version=decision.schema_version,
            request_id=request.request_id,
            capability=decision.capability.name,
            execution_kind=ExecutionKind.WORKER,
            output_schema=decision.result_schema,
            summary=summary or decision.reason,
            references=references,
            payload=payload,
        )

    def _build_fallback_result(
        self,
        request: RouteRequest,
        decision: RouteDecision,
        *,
        reason: str,
        error_code: str | None = None,
    ) -> FallbackResult:
        payload: dict[str, Any] = {
            "fallback_required": True,
            "reason": reason,
            "route": decision.to_dict(),
        }
        if error_code is not None:
            payload["error_code"] = error_code

        return FallbackResult(
            schema_version=decision.schema_version,
            request_id=request.request_id,
            capability="primary-model-fallback",
            execution_kind=ExecutionKind.FALLBACK,
            output_schema=decision.result_schema,
            summary=reason,
            references=request.references,
            payload=payload,
        )

    def _build_worker_message(
        self,
        request: RouteRequest,
        decision: RouteDecision,
        worker_context: CollectedContext,
    ) -> str:
        files = self._packaged_files(worker_context)
        reference_lines = [f"- {reference}" for reference in request.references]
        instruction = _worker_output_instruction(decision.result_schema, request)
        request_json = {
            "schema_version": SCHEMA_VERSION,
            "request_id": request.request_id,
            "operation": request.operation.value,
            "risk": request.risk.value,
            "capability": decision.capability.name,
            "execution_kind": decision.execution_kind.value,
            "output_schema": decision.result_schema,
            "intent": request.intent,
            "expected_output": request.expected_output,
            "context": request.context.to_dict(),
            "references": list(request.references),
            "payload": request.payload,
        }

        sections = [
            "You are the delegated Auto Router worker.",
            "Return only the requested JSON object. Do not add commentary, markdown, or fences.",
            instruction,
            f"Request JSON:\n{_safe_json_dumps(request_json)}",
        ]

        if files:
            number_lines = decision.result_schema == "summary"
            sections.append(
                "Files (each line is prefixed with its 1-based number and '|'):"
                if number_lines
                else "Files:"
            )
            for file_entry in files:
                content = (
                    _number_lines(file_entry["content"])
                    if number_lines
                    else file_entry["content"]
                )
                sections.append(
                    f"<file path={json.dumps(file_entry['path'], ensure_ascii=False)}>\n"
                    f"{content}\n</file>"
                )

        if reference_lines:
            sections.append("References:\n" + "\n".join(reference_lines))

        return "\n\n".join(sections)

    def _default_worker_executor(
        self,
        request: RouteRequest,
        decision: RouteDecision,
        prompt: str,
        timeout_seconds: int,
    ) -> tuple[str, str, Mapping[str, int]]:
        capability = decision.capability
        profile_name = capability.worker_profile
        if not profile_name:
            raise DispatchConfigurationError(
                f"Capability '{capability.name}' does not declare a worker profile."
            )

        profile, models = self._resolver.resolve_models(
            profile_name,
            backend=self._selected_worker_backend(request),
        )
        max_output_tokens = int(profile.get("max_output_tokens", 2000))
        wrapped_prompt = self._wrap_worker_prompt(prompt, max_output_tokens)
        if len(wrapped_prompt) <= self._resolver.MAX_PROMPT_CHARS:
            prompts = [wrapped_prompt]
        elif decision.result_schema == "summary":
            chunks = self._resolver.split_message(prompt)
            prompts = [
                self._wrap_worker_prompt(
                    (
                        f"Summarize corpus chunk {index} of {len(chunks)}. "
                        f"{_worker_output_instruction('summary', request)}\n\n"
                        f"{chunk}"
                    ),
                    max_output_tokens,
                )
                for index, chunk in enumerate(chunks, start=1)
            ]
            if any(
                len(chunk_prompt) > self._resolver.MAX_PROMPT_CHARS
                for chunk_prompt in prompts
            ):
                raise DispatchInputError(
                    "A worker chunk still exceeds the command-line prompt limit."
                )
        else:
            raise DispatchInputError(
                f"Worker prompt is {len(wrapped_prompt)} characters, exceeding the "
                f"{self._resolver.MAX_PROMPT_CHARS}-character limit."
            )

        environment = os.environ.copy()
        environment["AUTO_ROUTER_NESTED"] = "1"
        outputs: list[str] = []
        references: set[str] = set()
        selected_model = models[0]["model"]

        if len(prompts) == 1:
            output, selected_model, worker_metrics = self._execute_worker_prompt(
                request=request,
                capability=capability,
                models=models,
                prompt=prompts[0],
                timeout_seconds=timeout_seconds,
                environment=environment,
            )
            return output, selected_model, worker_metrics

        with concurrent.futures.ThreadPoolExecutor(
            max_workers=self._worker_concurrency()
        ) as executor:
            futures = [
                executor.submit(
                    self._execute_worker_prompt,
                    request=request,
                    capability=capability,
                    models=models,
                    prompt=chunk_prompt,
                    timeout_seconds=timeout_seconds,
                    environment=environment,
                )
                for chunk_prompt in prompts
            ]
            chunk_results = [future.result() for future in futures]

        total_worker_input_tokens = 0
        total_worker_output_tokens = 0
        for output, selected_model, worker_metrics in chunk_results:
            parsed_chunk = parse_worker_output(
                output,
                "summary",
                self._worker_output_limit(capability),
            )
            outputs.append(parsed_chunk["summary"])
            references.update(parsed_chunk["references"])
            total_worker_input_tokens += worker_metrics["worker_input_tokens"]
            total_worker_output_tokens += worker_metrics["worker_output_tokens"]

        combined = {
            "schema_version": SCHEMA_VERSION,
            "kind": "summary",
            "summary": "\n\n".join(outputs),
            "references": sorted(references),
        }
        return (
            _safe_json_dumps(combined),
            selected_model,
            {
                "worker_input_tokens": total_worker_input_tokens,
                "worker_output_tokens": total_worker_output_tokens,
            },
        )

    def _execute_worker_prompt(
        self,
        *,
        request: RouteRequest,
        capability: Capability,
        models: Sequence[Mapping[str, Any]],
        prompt: str,
        timeout_seconds: int,
        environment: Mapping[str, str],
    ) -> tuple[str, str, Mapping[str, int]]:
        last_error: Exception | None = None
        worker_input_tokens = 0
        worker_output_tokens = 0
        for index, model_entry in enumerate(models):
            backend = (
                _coalesce_text(model_entry.get("backend"))
                or self._selected_worker_backend(request)
            )
            if backend == "copilot_cli":
                command_builder = self._resolver.build_copilot_command
                output_validator = self._resolver.validate_worker_output
                worker_label = "Copilot CLI"
            elif backend == "claude_code_cli":
                command_builder = self._claude_backend.build_claude_command
                output_validator = self._claude_backend.validate_worker_output
                worker_label = "Claude Code CLI"
            else:
                raise DispatchConfigurationError(
                    f"Unsupported worker backend: {backend}"
                )

            command = command_builder(model_entry["model"], prompt)
            try:
                completed = self._subprocess_runner(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds,
                    check=False,
                    cwd=request.context.cwd or None,
                    env=environment,
                )
            except subprocess.TimeoutExpired:
                raise
            except OSError as exc:
                last_error = exc
                break

            worker_input_tokens += _approximate_tokens(prompt)
            worker_output_tokens += _approximate_tokens(completed.stdout)
            if completed.returncode == 0:
                return (
                    output_validator(completed.stdout),
                    model_entry["model"],
                    {
                        "worker_input_tokens": worker_input_tokens,
                        "worker_output_tokens": worker_output_tokens,
                    },
                )

            details = (completed.stderr or completed.stdout or "").strip()
            last_error = RuntimeError(
                f"{worker_label} failed with exit code {completed.returncode}: "
                f"{details[:1000]}"
            )
            if (
                index < len(models) - 1
                and self._resolver.is_retryable_failure(details)
            ):
                record_retry_event(
                    destination=self._telemetry_destination,
                    retry_count=index + 1,
                    route=capability.name,
                    reason=details[:200],
                )
                continue
            break

        if last_error is not None:
            raise last_error
        raise RuntimeError("Worker execution failed without a specific error.")

    def _selected_worker_backend(self, request: RouteRequest) -> str:
        requested = request.payload.get("worker_backend")
        if isinstance(requested, str) and requested.strip():
            return requested.strip()
        return env_value("AUTO_ROUTER_WORKER_BACKEND") or "copilot_cli"

    def _worker_concurrency(self) -> int:
        configured = env_value("AUTO_ROUTER_WORKER_CONCURRENCY")
        if configured:
            try:
                value = int(configured)
            except ValueError:
                value = DEFAULT_WORKER_CONCURRENCY
            if value > 0:
                return min(value, 8)
        return DEFAULT_WORKER_CONCURRENCY

    def _wrap_worker_prompt(self, prompt: str, max_output_tokens: int) -> str:
        return (
            f"{self._resolver.SYSTEM_PROMPT} Keep the response within approximately "
            f"{max_output_tokens} output tokens. "
            f"<worker-request-json>{_safe_json_dumps({'request': prompt})}</worker-request-json>"
        )

    def _worker_timeout_seconds(self, capability: Capability) -> int:
        return capability.policy.timeout_seconds

    def _worker_output_limit(self, capability: Capability) -> int:
        return max(4096, capability.policy.token_threshold * 4)

    def _collect_worker_context(self, request: RouteRequest) -> CollectedContext:
        paths = self._payload_paths(request)
        if not paths:
            raise DispatchInputError(
                "Worker execution requires at least one packaged path."
            )

        return collect_context(
            paths,
            repository=request.context.repository,
            cwd=request.context.cwd,
            branch=request.context.branch,
            references=request.references,
            independent_task_count=request.context.independent_task_count,
            context_usage_percent=request.context.context_usage_percent,
        )

    def _packaged_files(self, worker_context: CollectedContext) -> list[dict[str, Any]]:
        packaged: list[dict[str, Any]] = []
        for file_context in worker_context.files:
            if file_context.contains_binary or file_context.contains_sensitive_paths:
                continue
            path = Path(file_context.path)
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise DispatchInputError(str(exc)) from exc
            packaged.append(
                {
                    "path": file_context.path,
                    "content": content,
                    "content_hash": file_context.content_hash,
                }
            )
        return packaged

    def _worker_content_hashes(
        self,
        request: RouteRequest,
        worker_context: CollectedContext,
    ) -> dict[str, Any]:
        file_hashes = {
            file_context.path: file_context.content_hash
            for file_context in worker_context.files
            if file_context.content_hash is not None
        }
        return {
            "files": file_hashes,
            "references_digest": self._text_digest(
                _safe_json_dumps({"references": list(request.references)})
            ),
        }

    def _worker_cache_metadata(
        self,
        request: RouteRequest,
        decision: RouteDecision,
        worker_context: CollectedContext,
    ) -> dict[str, Any]:
        return {
            "operation": request.operation.value,
            "risk": request.risk.value,
            "capability": decision.capability.name,
            "worker_backend": self._selected_worker_backend(request),
            "execution_kind": decision.execution_kind.value,
            "output_schema": decision.result_schema,
            "file_count": request.context.file_count,
            "line_count": request.context.line_count,
            "token_count": request.context.token_count,
            "reference_count": request.context.reference_count,
            "independent_task_count": request.context.independent_task_count,
            "context_usage_percent": request.context.context_usage_percent,
            "explicit_context_usage": request.context.explicit_context_usage,
            "intent_digest": self._text_digest(request.intent),
            "expected_output_digest": self._text_digest(request.expected_output),
            "paths_digest": self._text_digest(
                _safe_json_dumps({"paths": self._payload_paths(request)})
            ),
            "worker_files": len(worker_context.files),
        }

    def _is_cache_sensitive(
        self,
        request: RouteRequest,
        worker_context: CollectedContext,
    ) -> bool:
        return bool(
            request.context.contains_sensitive_paths
            or request.context.contains_binary
            or any(
                file_context.contains_sensitive_paths or file_context.contains_binary
                for file_context in worker_context.files
            )
        )

    def _payload_paths(self, request: RouteRequest) -> list[str]:
        candidates = request.payload.get("paths")
        if isinstance(candidates, list):
            return [str(item) for item in candidates if isinstance(item, str) and item.strip()]
        if isinstance(candidates, str) and candidates.strip():
            return [candidates]

        files = request.payload.get("files")
        if isinstance(files, list):
            paths: list[str] = []
            for item in files:
                if isinstance(item, str) and item.strip():
                    paths.append(item)
                elif isinstance(item, Mapping):
                    path_value = item.get("path")
                    if isinstance(path_value, str) and path_value.strip():
                        paths.append(path_value)
            return paths

        path_value = request.payload.get("path")
        if isinstance(path_value, str) and path_value.strip():
            return [path_value]
        return []

    def _payload_independent_tasks(self, request: RouteRequest) -> list[Any]:
        for key in ("independent_tasks", "tasks", "task_list"):
            value = request.payload.get(key)
            if isinstance(value, Sequence) and not isinstance(value, str):
                return [
                    _normalize_json_object(item) if isinstance(item, Mapping) else item
                    for item in value
                ]
        return []

    def _text_digest(self, value: str | None) -> str | None:
        if value is None:
            return None
        digest = hashlib.sha256()
        digest.update(value.encode("utf-8"))
        return digest.hexdigest()


def _worker_output_instruction(schema_name: str, request: RouteRequest) -> str:
    if schema_name == "summary":
        return (
            "Output contract: return only JSON with keys "
            '{"schema_version":1,"kind":"summary","summary":"...","references":["..."]}. '
            "The summary must be concise, non-empty text. Cite source locations as "
            "path:Lstart-Lend using the supplied line numbers. The references array must "
            "contain only strings from the supplied references."
        )

    if schema_name == "candidate_code":
        return (
            "Output contract: return only JSON with keys "
            '{"schema_version":1,"kind":"candidate_code","content":"...","language":"...","target":"..."}. '
            "The content field must contain the candidate code. Optional language and "
            "target fields may be included when relevant."
        )

    raise DispatchConfigurationError(f"Unknown worker schema: {schema_name}")


def _number_lines(content: str) -> str:
    return "\n".join(
        f"{number}|{line}"
        for number, line in enumerate(content.splitlines(), start=1)
    )


def _approximate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0


def _build_dispatcher_from_namespace(namespace: argparse.Namespace) -> RouterDispatcher:
    registry = CapabilityRegistry.from_default()
    capabilities_path = getattr(namespace, "capabilities_path", None)
    if capabilities_path:
        registry = CapabilityRegistry(capabilities_path)
    return RouterDispatcher(registry=registry)


def main(argv: Sequence[str] | None = None) -> int:
    effective_argv = list(argv) if argv is not None else sys.argv[1:]
    if effective_argv and effective_argv[0] == "report":
        from .gain import run_report
        return run_report(effective_argv[1:])
    parser = build_parser()
    try:
        namespace = parser.parse_args(effective_argv)
        request = build_request_from_cli(namespace)
        dispatcher = _build_dispatcher_from_namespace(namespace)
        if namespace.command == "route":
            decision = dispatcher.route(request)
            print(_safe_json_dumps(decision.to_dict()))
            return 0

        result = dispatcher.execute(request)
        print(_safe_json_dumps(result.to_dict()))
        return 0
    except (DispatchInputError, ContractError, PolicyRoutingError, DispatchConfigurationError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - defensive guardrail
        print(f"Error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


__all__ = [
    "DispatchConfigurationError",
    "DispatchInputError",
    "DispatchedPayload",
    "RouterDispatcher",
    "build_parser",
    "build_request_from_cli",
    "load_request_payload",
    "main",
]
