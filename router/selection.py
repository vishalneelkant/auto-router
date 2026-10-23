"""Deterministic, host-native profile recommendations for delegated tasks."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .compat import env_value


AUTO_SELECTION_ENABLED_ENV = "AUTO_ROUTER_AUTO_SELECTION_ENABLED"


@dataclass(frozen=True, slots=True)
class NativeProfile:
    profile_id: str
    agent_name: str
    model: str
    effort: str | None = None


@dataclass(frozen=True, slots=True)
class ProfileRecommendation:
    tier: str
    profile_id: str
    reason: str


_PROFILES: dict[str, dict[str, NativeProfile]] = {
    "claude": {
        "quick": NativeProfile("quick-reader", "auto-router:quick-reader", "haiku", "low"),
        "standard": NativeProfile(
            "standard-worker", "auto-router:standard-worker", "sonnet", "medium"
        ),
        "deep": NativeProfile(
            "deep-investigator", "auto-router:deep-investigator", "opus", "high"
        ),
    },
    "copilot": {
        "quick": NativeProfile(
            "quick-reader", "auto-router-quick-reader", "gpt-5-mini"
        ),
        "standard": NativeProfile(
            "standard-worker", "auto-router-standard-worker", "gpt-6-luna"
        ),
        "deep": NativeProfile(
            "deep-investigator", "auto-router-deep-investigator", "claude-sonnet-4.6"
        ),
    },
}

_RISK_OR_DEBUG = re.compile(
    r"\b(?:security|vulnerabilit(?:y|ies)|exploit|credential|secret|"
    r"authentication|authorization|permission|production|deploy(?:ment)?|"
    r"(?:database|schema|data)\s+migrations?|migrat\w*\s+(?:the\s+)?(?:database|schema|data)|"
    r"data loss|irreversible|debug(?:ging)?|bugs?|failing|"
    r"fail(?:s|ed|ure|ures)?|stack trace|traceback|incident|exceptions?|regressions?|"
    r"break(?:s|ing)?|broke|broken|wrong|crash(?:es|ed|ing)?|"
    r"errors?(?!\s+(?:handling|messages?)\b)|"
    r"(?:not|n't)\s+working|doesn't\s+work|does\s+not\s+work|"
    r"why\s+(?:does|is|did|are|do|isn't|doesn't))\b",
    re.IGNORECASE,
)
_EXPLICIT_MODEL = re.compile(
    r"\b(?:use|select|choose|set|switch to)\s+(?:the\s+)?"
    r"(?:model\s+)?(?:haiku|sonnet|opus|gpt[-\w.]+|auto)\b|"
    r"\b(?:model|effort|thinking)\s*[:=]\s*[a-z0-9._-]+\b",
    re.IGNORECASE,
)
_AMBIGUOUS = re.compile(
    r"\b(?:maybe|perhaps|not sure|unsure|what should|should i|how should|"
    r"help me decide|which (?:model|approach|profile))\b",
    re.IGNORECASE,
)
_DEEP_TASK = re.compile(
    r"\b(?:architecture|trade[- ]?offs?|system[- ]wide|multi[- ](?:step|file)|"
    r"multiple modules|across (?:the )?(?:repo|repository|codebase|modules|services)|"
    r"complex|comprehensive|end[- ]to[- ]end|performance|concurrency|reliability)\b",
    re.IGNORECASE,
)
_ANALYSIS_TASK = re.compile(
    r"\b(?:analy[sz]e|evaluate|compare|design|assess|plan)\b",
    re.IGNORECASE,
)
_STANDALONE_DEEP_ANALYSIS = re.compile(
    r"\b(?:evaluate|compare|design|assess)\b",
    re.IGNORECASE,
)
_QUESTION_START = re.compile(r"^\W*(?:what|how|where|which|who|when)\b", re.IGNORECASE)
_READ_TASK = re.compile(
    r"\b(?:summari[sz]e|explain|describe|find|locate|list|trace|read|review|"
    r"understand|show)\b",
    re.IGNORECASE,
)
_IMPLEMENTATION_TASK = re.compile(
    r"\b(?:implement|add|create|update|change|refactor|modify|write|build|generate|"
    r"fix|rename|bump|upgrade|remove|delete|move|extract|address|apply|document)\b",
    re.IGNORECASE,
)


def auto_selection_enabled(value: str | None = None) -> bool:
    """Return the feature-flag value, enabled by default."""
    if value is None:
        return True
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on", "enabled"}:
        return True
    if normalized in {"0", "false", "no", "off", "disabled"}:
        return False
    raise ValueError(
        f"{AUTO_SELECTION_ENABLED_ENV} must be a boolean value "
        "(true/false, 1/0, yes/no, on/off, or enabled/disabled)."
    )


def selection_enabled_from_environment() -> bool:
    return auto_selection_enabled(env_value(AUTO_SELECTION_ENABLED_ENV))


def profile_for(host: str, tier: str) -> NativeProfile:
    normalized_host = host.strip().lower()
    normalized_tier = tier.strip().lower()
    try:
        return _PROFILES[normalized_host][normalized_tier]
    except KeyError as exc:
        raise ValueError(
            f"Unsupported profile selection: host={host!r}, tier={tier!r}."
        ) from exc


def recommend_profile(prompt: str) -> ProfileRecommendation | None:
    """Select only clear, low-risk task profiles; leave uncertain work to the host."""
    normalized_prompt = prompt.strip()
    if not normalized_prompt:
        return None
    if _RISK_OR_DEBUG.search(normalized_prompt):
        return None
    if _EXPLICIT_MODEL.search(normalized_prompt):
        return None
    if _AMBIGUOUS.search(normalized_prompt):
        return None

    deep_task = _DEEP_TASK.search(normalized_prompt)
    if (
        deep_task
        and (
            _READ_TASK.search(normalized_prompt)
            or _IMPLEMENTATION_TASK.search(normalized_prompt)
            or _ANALYSIS_TASK.search(normalized_prompt)
        )
    ) or _STANDALONE_DEEP_ANALYSIS.search(normalized_prompt):
        return ProfileRecommendation(
            "deep",
            "deep-investigator",
            "the request explicitly signals substantial analysis or broad scope",
        )

    read_start = 0 if _QUESTION_START.search(normalized_prompt) else None
    read_match = _READ_TASK.search(normalized_prompt)
    if read_start is None and read_match:
        read_start = read_match.start()
    implementation_match = _IMPLEMENTATION_TASK.search(normalized_prompt)

    # The leading verb states the task; a later verb is usually only context.
    if implementation_match and (
        read_start is None or implementation_match.start() < read_start
    ):
        return ProfileRecommendation(
            "standard",
            "standard-worker",
            "the request is a bounded implementation task",
        )

    if read_start is not None:
        return ProfileRecommendation(
            "quick",
            "quick-reader",
            "the request is a focused read-only lookup or summary",
        )
    return None


def format_profile_hint(host: str, recommendation: ProfileRecommendation) -> str:
    profile = profile_for(host, recommendation.tier)
    return (
        f"Auto Router profile recommendation: {profile.agent_name}. If delegating, "
        "use the native agent; keep host in control, no CLI subprocess, respect "
        "user model choices."
    )
