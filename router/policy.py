"""Deterministic capability routing for Auto Router."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .contracts import (
    Capability,
    ExecutionKind,
    Operation,
    ReferenceRequirement,
    Risk,
    RouteDecision,
    RouteRequest,
)
from .registry import CapabilityRegistry
from .selection import is_writer_generation_intent


_RISK_ORDER = {
    Risk.LOW: 0,
    Risk.MEDIUM: 1,
    Risk.HIGH: 2,
}

_GRAPH_KEYWORDS = (
    "caller",
    "callees",
    "dependency",
    "dependencies",
    "impact",
    "architecture",
    "structural",
    "graph",
    "review analysis",
    "relationship",
    "flow",
)
_DEBUG_KEYWORDS = (
    "debug",
    "debugging",
    "troubleshoot",
    "trace",
    "investigate",
)
_PRECISE_EDIT_KEYWORDS = (
    "precise",
    "surgical",
    "exact",
    "line by line",
    "line-by-line",
    "targeted edit",
    "specific edit",
)
_AMBIGUOUS_KEYWORDS = (
    "ambiguous",
    "uncertain",
    "unsure",
    "maybe",
    "clarify",
    "low confidence",
)


@dataclass(frozen=True, slots=True)
class PolicyRouterConfig:
    """Configurable guardrails for deterministic routing."""

    minimum_confidence: float = 0.6
    fallback_confidence: float = 0.35
    bulk_reader_confidence: float = 0.97
    bulk_writer_confidence: float = 0.93
    knowledge_graph_confidence: float = 0.96
    parallel_agents_confidence: float = 0.95


@dataclass(frozen=True, slots=True)
class RouteResult:
    capability_name: str
    reason_code: str
    confidence: float
    explanation: str


class PolicyRoutingError(ValueError):
    """Raised when a routing decision cannot be produced."""


class DeterministicPolicyRouter:
    """Routes requests using only explicit request and context signals."""

    def __init__(
        self,
        registry: CapabilityRegistry | None = None,
        *,
        config: PolicyRouterConfig | None = None,
    ) -> None:
        self._registry = registry or CapabilityRegistry.from_default()
        self._config = config or PolicyRouterConfig()

    @property
    def registry(self) -> CapabilityRegistry:
        return self._registry

    @property
    def config(self) -> PolicyRouterConfig:
        return self._config

    def route(self, request: RouteRequest) -> RouteDecision:
        guardrail = self._guardrail_route(request)
        if guardrail is not None:
            return self._build_decision(request, guardrail)

        graph_route = self._knowledge_graph_route(request)
        if graph_route is not None:
            return self._build_decision(request, graph_route)

        parallel_route = self._parallel_route(request)
        if parallel_route is not None:
            return self._build_decision(request, parallel_route)

        bulk_reader_route = self._bulk_reader_route(request)
        if bulk_reader_route is not None:
            return self._build_decision(request, bulk_reader_route)

        bulk_writer_route = self._bulk_writer_route(request)
        if bulk_writer_route is not None:
            return self._build_decision(request, bulk_writer_route)

        return self._build_decision(
            request,
            RouteResult(
                capability_name="primary-model-fallback",
                reason_code="primary_model_fallback",
                confidence=0.75,
                explanation=(
                    "Use the primary model because no specialized capability matched the request."
                ),
            ),
        )

    def _guardrail_route(self, request: RouteRequest) -> RouteResult | None:
        context = request.context
        if context.contains_sensitive_paths or context.contains_binary:
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="sensitive_context_fallback",
                confidence=0.99,
                explanation=(
                    "Use the primary model because the context contains sensitive or binary files."
                ),
            )

        if (
            request.operation is Operation.EDIT
            and (context.has_uncommitted_changes or context.has_untracked_files)
        ):
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="high_risk_context_fallback",
                confidence=0.98,
                explanation=(
                    "Use the primary model because the working tree is dirty or has untracked files."
                ),
            )

        if self._request_risk_is_high(request.risk):
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="high_risk_fallback",
                confidence=0.99,
                explanation="Use the primary model because the request risk is high.",
            )

        if self._is_debugging_request(request):
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="debugging_fallback",
                confidence=0.98,
                explanation=(
                    "Use the primary model because debugging requests require direct reasoning."
                ),
            )

        if self._is_precise_edit_request(request):
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="precise_edit_fallback",
                confidence=0.97,
                explanation=(
                    "Use the primary model because the request asks for precise edits rather than repetitive boilerplate."
                ),
            )

        confidence = self._request_confidence(request)
        if confidence is not None and confidence < self._config.minimum_confidence:
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="low_confidence_fallback",
                confidence=self._config.fallback_confidence,
                explanation=(
                    f"Use the primary model because the request confidence is {confidence:.3g}, below the {self._config.minimum_confidence:.3g} minimum."
                ),
            )

        if self._is_ambiguous_request(request):
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="ambiguous_request_fallback",
                confidence=self._config.fallback_confidence,
                explanation=(
                    "Use the primary model because the request is ambiguous and needs direct reasoning."
                ),
            )

        if request.operation is Operation.TEST and request.context.independent_task_count < 2:
            return RouteResult(
                capability_name="primary-model-fallback",
                reason_code="test_execution_fallback",
                confidence=0.95,
                explanation=(
                    "Use the primary model because test execution stays with the parent unless it is explicitly split into independent tasks."
                ),
            )

        return None

    def _knowledge_graph_route(self, request: RouteRequest) -> RouteResult | None:
        if request.operation not in {
            Operation.SEARCH,
            Operation.REVIEW,
            Operation.ARCHITECTURE,
            Operation.ANALYSIS,
        }:
            return None
        if request.operation in {Operation.SEARCH, Operation.REVIEW} and not self._matches_any_keyword(
            request,
            _GRAPH_KEYWORDS,
        ):
            return None

        capability = self._get_capability("knowledge-graph")
        if not self._is_eligible(capability, request, require_reference_match=False):
            return None

        return RouteResult(
            capability_name=capability.name,
            reason_code="knowledge_graph_structural_analysis",
            confidence=self._config.knowledge_graph_confidence,
            explanation=(
                "Use knowledge-graph because the request asks for structural analysis or relationship tracing."
            ),
        )

    def _parallel_route(self, request: RouteRequest) -> RouteResult | None:
        if request.context.independent_task_count < 2:
            return None

        capability = self._get_capability("parallel-agents")
        if not self._is_eligible(capability, request, require_reference_match=False):
            return None

        return RouteResult(
            capability_name=capability.name,
            reason_code="parallel_agents_independent_tasks",
            confidence=self._config.parallel_agents_confidence,
            explanation=(
                f"Use parallel-agents because the request contains {request.context.independent_task_count} independent tasks."
            ),
        )

    def _bulk_reader_route(self, request: RouteRequest) -> RouteResult | None:
        if request.operation not in {Operation.READ, Operation.SEARCH, Operation.REVIEW}:
            return None

        capability = self._get_capability("bulk-reader")
        policy = capability.policy
        if not (
            request.context.file_count >= policy.file_threshold
            or request.context.line_count > policy.line_threshold
            or request.context.token_count >= policy.token_threshold
        ):
            return None
        if not self._is_eligible(capability, request, require_reference_match=False):
            return None

        return RouteResult(
            capability_name=capability.name,
            reason_code="bulk_reader_large_context",
            confidence=self._config.bulk_reader_confidence,
            explanation=(
                "Use bulk-reader because the request is a large read or summary across multiple files."
            ),
        )

    def _bulk_writer_route(self, request: RouteRequest) -> RouteResult | None:
        if request.operation is not Operation.GENERATE:
            return None
        if not request.references:
            return None
        writer_intent = " ".join(
            part
            for part in (
                request.intent,
                request.expected_output,
                " ".join(
                    value for value in request.payload.values() if isinstance(value, str)
                ),
            )
            if part
        )
        if not is_writer_generation_intent(writer_intent):
            return None

        capability = self._get_capability("bulk-writer")
        if not self._is_eligible(capability, request, require_reference_match=True):
            return None

        return RouteResult(
            capability_name=capability.name,
            reason_code="bulk_writer_repetitive_generate",
            confidence=self._config.bulk_writer_confidence,
            explanation=(
                "Use bulk-writer because the request is repetitive, low risk, and grounded by references."
            ),
        )

    def _build_decision(self, request: RouteRequest, route: RouteResult) -> RouteDecision:
        capability = self._get_capability(route.capability_name)
        payload = {
            "reason_code": route.reason_code,
            "confidence": route.confidence,
            "explanation": route.explanation,
            "selected_capability": capability.name,
            "selected_execution_kind": capability.policy.execution_kind.value,
            "selected_output_schema": capability.policy.output_schema,
            "operation": request.operation.value,
            "risk": request.risk.value,
            "file_count": request.context.file_count,
            "line_count": request.context.line_count,
            "token_count": request.context.token_count,
            "reference_count": request.context.reference_count,
            "independent_task_count": request.context.independent_task_count,
            "context_usage_percent": request.context.context_usage_percent,
        }
        return RouteDecision(
            schema_version=request.schema_version,
            request_id=request.request_id,
            capability=capability,
            execution_kind=capability.policy.execution_kind,
            result_schema=capability.policy.output_schema,
            reason=route.explanation,
            payload=payload,
        )

    def _get_capability(self, name: str) -> Capability:
        try:
            return self._registry.get(name)
        except KeyError as exc:
            raise PolicyRoutingError(f"Missing capability in registry: {name}") from exc

    def _is_eligible(
        self,
        capability: Capability,
        request: RouteRequest,
        *,
        require_reference_match: bool,
    ) -> bool:
        policy = capability.policy
        if request.operation not in policy.operations:
            return False
        if self._risk_rank(request.risk) > self._risk_rank(policy.risk_ceiling):
            return False
        if (
            policy.reference_requirement is ReferenceRequirement.REQUIRED
            and request.context.reference_count <= 0
        ):
            return False
        if require_reference_match and request.context.reference_count <= 0:
            return False
        if policy.min_independent_tasks > 0 and (
            request.context.independent_task_count < policy.min_independent_tasks
        ):
            return False
        if request.context.token_count < policy.min_token_threshold:
            return False

        if capability.name == "bulk-reader":
            return (
                request.context.file_count >= policy.file_threshold
                or request.context.line_count > policy.line_threshold
                or request.context.token_count >= policy.token_threshold
            )
        if capability.name == "bulk-writer":
            return (
                request.context.file_count <= policy.file_threshold
                and request.context.line_count <= policy.line_threshold
                and request.context.token_count <= policy.token_threshold
            )
        if capability.name == "knowledge-graph":
            return (
                request.context.file_count <= policy.file_threshold
                and request.context.line_count <= policy.line_threshold
                and request.context.token_count <= policy.token_threshold
            )
        if capability.name == "parallel-agents":
            return (
                request.context.file_count <= policy.file_threshold
                and request.context.line_count <= policy.line_threshold
                and request.context.token_count <= policy.token_threshold
            )
        return True

    def _risk_rank(self, risk: Risk) -> int:
        return _RISK_ORDER[risk]

    def _request_risk_is_high(self, risk: Risk) -> bool:
        return risk is Risk.HIGH

    def _request_confidence(self, request: RouteRequest) -> float | None:
        for key in ("confidence", "confidence_score", "route_confidence"):
            value = request.payload.get(key)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            confidence = float(value)
            if confidence > 1.0 and confidence <= 100.0:
                confidence /= 100.0
            if confidence < 0.0 or confidence > 1.0:
                continue
            return confidence
        return None

    def _is_debugging_request(self, request: RouteRequest) -> bool:
        if request.operation is Operation.DEBUG:
            return True
        return self._matches_any_keyword(request, _DEBUG_KEYWORDS)

    def _is_precise_edit_request(self, request: RouteRequest) -> bool:
        if request.operation is not Operation.EDIT:
            return False
        return self._matches_any_keyword(request, _PRECISE_EDIT_KEYWORDS) or bool(
            request.payload.get("precise_edit")
            or request.payload.get("precise")
            or request.payload.get("surgical")
        )

    def _is_ambiguous_request(self, request: RouteRequest) -> bool:
        return bool(
            request.payload.get("ambiguous")
            or request.payload.get("uncertain")
            or request.payload.get("low_confidence")
            or self._matches_any_keyword(request, _AMBIGUOUS_KEYWORDS)
        )

    def _matches_any_keyword(self, request: RouteRequest, keywords: Iterable[str]) -> bool:
        haystack = " ".join(
            part
            for part in (
                request.intent,
                request.expected_output,
                " ".join(
                    str(value)
                    for value in request.payload.values()
                    if isinstance(value, str)
                ),
            )
            if part
        ).lower()
        return any(keyword in haystack for keyword in keywords)


def route_request(
    request: RouteRequest,
    *,
    registry: CapabilityRegistry | None = None,
    config: PolicyRouterConfig | None = None,
) -> RouteDecision:
    return DeterministicPolicyRouter(registry=registry, config=config).route(request)


__all__ = [
    "DeterministicPolicyRouter",
    "PolicyRouterConfig",
    "PolicyRoutingError",
    "RouteResult",
    "route_request",
]
