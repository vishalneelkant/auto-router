from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .contracts import RouteDecision, RouteRequest


@dataclass(frozen=True, slots=True)
class ClassifierResult:
    """A bounded optional suggestion for otherwise unresolved requests."""

    decision: RouteDecision
    confidence: float


class RouteClassifier(Protocol):
    def classify(
        self,
        request: RouteRequest,
        *,
        timeout_seconds: int,
    ) -> ClassifierResult | None:
        """Return a suggestion or None without performing the routed work."""


class DisabledClassifier:
    """Default extension point; deterministic policy remains authoritative."""

    def classify(
        self,
        request: RouteRequest,
        *,
        timeout_seconds: int,
    ) -> ClassifierResult | None:
        return None


def accept_classifier_result(
    result: ClassifierResult | None,
    *,
    minimum_confidence: float,
) -> RouteDecision | None:
    if result is None:
        return None
    if not 0 <= result.confidence <= 1:
        return None
    if result.confidence < minimum_confidence:
        return None
    return result.decision
