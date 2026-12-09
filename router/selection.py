"""Deterministic native-agent and advisory skill recommendations for tasks."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .compat import env_value


AUTO_SELECTION_ENABLED_ENV = "AUTO_ROUTER_AUTO_SELECTION_ENABLED"
WRITER_SELECTION_ENABLED_ENV = "AUTO_ROUTER_WRITER_SELECTION_ENABLED"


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
    kind: str = "native-agent"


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
_WRITER_GENERATION_START = re.compile(
    r"^\W*(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
    r"(?P<verb>generate|write|create|build|add|scaffold)\b",
    re.IGNORECASE,
)
_WRITER_REPETITIVE = re.compile(
    r"\b(?:boilerplate|repetitive|repeat(?:ed|ing)?|templates?|scaffold(?:s|ing)?)\b",
    re.IGNORECASE,
)
_WRITER_REFERENCE_TEST = re.compile(
    r"\btests?\b.*\b(?:matching|following|using)\s+(?:the\s+)?"
    r"reference(?:\s+(?:code|implementation))?(?:['’]s)?\s+"
    r"(?:style|patterns?)\b",
    re.IGNORECASE | re.DOTALL,
)
_WRITER_EXCLUSIONS = re.compile(
    r"\b(?:auth|authn|authz|oauth|secrets?|credentials?|permissions?|"
    r"sensitive|private|pii|passwords?|tokens?|encryption|cryptograph\w*|"
    r"secur\w*|risks?|unsafe|destructive|architect\w*|design|redesign\w*|"
    r"migrat\w*|deploy\w*|production|"
    r"troubleshoot\w*|investigat\w*|diagnos\w*|"
    r"ambiguous|ambiguity|uncertain|clarify|low confidence|"
    r"precise|surgical|exact|line[- ]by[- ]line|targeted edit|specific edit|"
    r"edit|update|change|modify|refactor|fix|replace|remove|delete|"
    r"run|execute|"
    r"test\s+execution)\b",
    re.IGNORECASE,
)


def _selection_flag_enabled(value: str | None, *, name: str, default: bool) -> bool:
    """Parse a selection flag using the shared boolean vocabulary."""
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on", "enabled"}:
        return True
    if normalized in {"0", "false", "no", "off", "disabled"}:
        return False
    raise ValueError(
        f"{name} must be a boolean value "
        "(true/false, 1/0, yes/no, on/off, or enabled/disabled)."
    )


def auto_selection_enabled(value: str | None = None) -> bool:
    """Return the feature-flag value, enabled by default."""
    return _selection_flag_enabled(
        value, name=AUTO_SELECTION_ENABLED_ENV, default=True
    )


def selection_enabled_from_environment() -> bool:
    return auto_selection_enabled(env_value(AUTO_SELECTION_ENABLED_ENV))


def writer_selection_enabled_from_environment() -> bool:
    """Return the opt-in writer trial flag, including legacy-name compatibility."""
    return _selection_flag_enabled(
        env_value(WRITER_SELECTION_ENABLED_ENV),
        name=WRITER_SELECTION_ENABLED_ENV,
        default=False,
    )


def is_writer_generation_intent(prompt: str) -> bool:
    """Recognize conservative candidate-generation intent, not execution authority."""
    normalized_prompt = prompt.strip()
    generation = _WRITER_GENERATION_START.search(normalized_prompt)
    if generation is None:
        return False
    if any(
        pattern.search(normalized_prompt)
        for pattern in (
            _RISK_OR_DEBUG,
            _EXPLICIT_MODEL,
            _AMBIGUOUS,
            _WRITER_EXCLUSIONS,
        )
    ):
        return False
    # Multiple candidate files alone are formatting scope, not deep reasoning.
    # Inspect every signal so a multi-file mention cannot hide broader scope.
    if any(
        match.group().lower() not in {"multi-file", "multi file"}
        for match in _DEEP_TASK.finditer(normalized_prompt)
    ):
        return False
    return bool(
        generation.group("verb").lower() == "scaffold"
        or _WRITER_REPETITIVE.search(normalized_prompt)
        or _WRITER_REFERENCE_TEST.search(normalized_prompt)
    )


def profile_for(host: str, tier: str) -> NativeProfile:
    normalized_host = host.strip().lower()
    normalized_tier = tier.strip().lower()
    try:
        return _PROFILES[normalized_host][normalized_tier]
    except KeyError as exc:
        raise ValueError(
            f"Unsupported profile selection: host={host!r}, tier={tier!r}."
        ) from exc


def has_explicit_model_choice(prompt: str) -> bool:
    """Return whether a prompt explicitly names a model or effort setting."""
    return bool(_EXPLICIT_MODEL.search(prompt.strip()))


def recommend_profile(
    prompt: str, *, writer_enabled: bool | None = None
) -> ProfileRecommendation | None:
    """Select only clear, low-risk task profiles; leave uncertain work to the host."""
    normalized_prompt = prompt.strip()
    if not normalized_prompt:
        return None
    if _RISK_OR_DEBUG.search(normalized_prompt):
        return None
    if has_explicit_model_choice(normalized_prompt):
        return None
    if _AMBIGUOUS.search(normalized_prompt):
        return None

    if writer_enabled is None:
        writer_enabled = writer_selection_enabled_from_environment()
    if writer_enabled and is_writer_generation_intent(normalized_prompt):
        return ProfileRecommendation(
            "writer",
            "bulk-writer",
            "the request explicitly asks for repetitive or reference-style generation",
            kind="skill",
        )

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
    """Format skill guidance separately from the existing native-agent hints."""
    if host.strip().lower() == "codex":
        guidance = {
            "quick": (
                "Prefer targeted reads and concise findings with path and line references. "
                "For broad read-only work, use the bulk-reader skill and a Codex-native "
                "subagent when useful. Do not launch an external worker CLI."
            ),
            "standard": (
                "Keep implementation bounded to the requested scope. The parent reviews "
                "the diff and performs requested verification."
            ),
            "deep": (
                "Use direct reasoning for broad analysis. Split independent read-only "
                "investigation across Codex-native subagents only when useful; keep "
                "debugging and high-risk work with the parent."
            ),
        }
        if recommendation.tier == "writer":
            return ""
        return (
            f"Auto Router profile recommendation: {recommendation.profile_id}. "
            f"{guidance[recommendation.tier]} This is advisory and does not change "
            "the selected Codex model or authorize execution."
        )
    if recommendation.kind == "skill" and recommendation.profile_id == "bulk-writer":
        backends = {"claude": "claude_code_cli", "copilot": "copilot_cli"}
        try:
            backend = backends[host.strip().lower()]
        except KeyError as exc:
            raise ValueError(f"Unsupported skill recommendation host: {host!r}.") from exc
        return (
            "Auto Router skill recommendation: bulk-writer. Consider the CLI-backed "
            f"bulk-writer skill with worker backend {backend} for candidate-only output. "
            "The parent must first gather real, existing reference files and confirm "
            "scope and policy context gates, including risk and input budgets; "
            "this recommendation does not authorize execution. The parent reviews "
            "candidates, applies approved changes, and runs relevant tests. Respect "
            "user model choices; do not force model overrides."
        )
    profile = profile_for(host, recommendation.tier)
    return (
        f"Auto Router profile recommendation: {profile.agent_name}. If delegating, "
        "use the native agent; keep host in control, no CLI subprocess, respect "
        "user model choices."
    )
