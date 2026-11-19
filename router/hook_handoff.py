from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import prompt_context
from .compat import UTF8_TEXT_KWARGS, utf8_child_environment
from .contracts import SCHEMA_VERSION
from .parent_model import detect_parent_model
from .selection import (
    ProfileRecommendation,
    format_profile_hint,
    has_explicit_model_choice,
)


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
ROUTER_CLI = PLUGIN_ROOT / "router" / "cli.py"
HOOK_EXECUTION_TIMEOUT_SECONDS = 145
NATIVE_READER_SUMMARY_TOKEN_BUDGET = 256
GENERIC_READ_QUESTION = (
    "Return a compact outline: one line per key declaration or section as "
    "'L<start>-L<end> <name>: <purpose>', then any important caveats. "
    "Omit unremarkable code."
)
TASK_READ_QUESTION_TEMPLATE = (
    "The user's current task: {task}\n"
    "Answer what is relevant to that task first, citing 'path:L<start>-L<end>'. "
    "Then add a compact outline of the remaining key declarations. "
    "Omit unremarkable code."
)
SUPPORTED_BACKENDS = frozenset({"copilot_cli", "claude_code_cli"})


class HookHandoffError(RuntimeError):
    """Raised when a hook cannot produce a validated worker summary."""


@dataclass(frozen=True, slots=True)
class HookHandoff:
    summary: str
    references: tuple[str, ...]
    model: str | None


def build_read_question(task: str | None) -> str:
    """Return the worker question, grounded in the user's task when known."""
    if task and task.strip():
        return TASK_READ_QUESTION_TEMPLATE.format(task=task.strip())
    return GENERIC_READ_QUESTION


def read_hook_context(event: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """Return (task prompt, parent model, model source) for a read hook event."""
    entry = prompt_context.load(prompt_context.session_key(event))
    model, source = detect_parent_model(event)
    return (entry["prompt"] if entry else None), model, source


def run_read_handoff(
    event_json: str,
    *,
    worker_backend: str,
    question: str | None = None,
    parent_model: str | None = None,
    parent_model_source: str | None = None,
) -> HookHandoff:
    if worker_backend not in SUPPORTED_BACKENDS:
        raise HookHandoffError(f"Unsupported worker backend: {worker_backend}")

    command = [
        sys.executable,
        str(ROUTER_CLI),
        "execute",
        "--request-file",
        "-",
        "--question",
        build_read_question(question),
        "--worker-backend",
        worker_backend,
    ]
    if parent_model:
        command.extend(["--parent-model", parent_model])
        if parent_model_source:
            command.extend(["--parent-model-source", parent_model_source])
    try:
        completed = subprocess.run(
            command,
            input=event_json,
            capture_output=True,
            timeout=HOOK_EXECUTION_TIMEOUT_SECONDS,
            check=False,
            cwd=Path.cwd(),
            env=utf8_child_environment(),
            **UTF8_TEXT_KWARGS,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise HookHandoffError(f"Router execution failed: {exc}") from exc

    if completed.returncode != 0:
        details = (completed.stderr or completed.stdout).strip()
        if details:
            details = details[:500]
        else:
            details = "the router command returned a non-zero exit code"
        raise HookHandoffError(details)

    try:
        result: Any = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise HookHandoffError("Router returned invalid JSON.") from exc

    if not isinstance(result, dict):
        raise HookHandoffError("Router result must be a JSON object.")
    if (
        result.get("execution_kind") != "worker"
        or result.get("capability") != "bulk-reader"
    ):
        reason = result.get("summary")
        if not isinstance(reason, str) or not reason.strip():
            reason = "router did not return a bulk-reader worker result"
        raise HookHandoffError(reason[:500])
    if (
        result.get("schema_version") != SCHEMA_VERSION
        or result.get("output_schema") != "summary"
    ):
        raise HookHandoffError("Router result does not match the summary schema.")

    payload = result.get("payload")
    worker_output = payload.get("worker_output") if isinstance(payload, dict) else None
    if not isinstance(worker_output, dict):
        raise HookHandoffError("Router worker result is missing its validated output.")

    summary = worker_output.get("summary")
    references = worker_output.get("references")
    if not isinstance(summary, str) or not summary.strip():
        raise HookHandoffError("Router worker summary is empty or invalid.")
    if not isinstance(references, list) or not all(
        isinstance(reference, str) for reference in references
    ):
        raise HookHandoffError("Router worker references are invalid.")

    model = payload.get("model")
    return HookHandoff(
        summary=summary.strip(),
        references=tuple(references),
        model=model if isinstance(model, str) and model.strip() else None,
    )


def format_handoff_reason(handoff: HookHandoff) -> str:
    sections = [
        "Auto Router summarized this file without loading its full contents.",
        f"Summary:\n{handoff.summary}",
    ]
    if handoff.references:
        references = "\n".join(f"- {item}" for item in handoff.references)
        sections.append(f"References:\n{references}")
    if handoff.model:
        sections.append(f"Worker model: {handoff.model}")
    sections.append(
        "Use this outline for the current task; read only the needed line ranges "
        "with a targeted view if exact code is required."
    )
    return "\n\n".join(sections)


def format_native_read_recommendation(
    host: str,
    path: str,
    source_tokens: int,
    minimum_source_tokens: int,
    task_prompt: str | None = None,
) -> str | None:
    """Recommend a native reader only for positive estimated context savings."""
    if source_tokens < minimum_source_tokens or (
        task_prompt and has_explicit_model_choice(task_prompt)
    ):
        return None

    recommendation = ProfileRecommendation(
        "quick",
        "quick-reader",
        "the full-file read is large enough to benefit from a compact native-agent summary",
    )
    profile_hint = format_profile_hint(host, recommendation)
    recommendation_tokens = max(1, (len(profile_hint) + 3) // 4)
    estimated_net_savings = (
        source_tokens
        - NATIVE_READER_SUMMARY_TOKEN_BUDGET
        - recommendation_tokens
    )
    if estimated_net_savings <= 0:
        return None

    return "\n\n".join(
        (
            "Auto Router blocked this full-file read because its estimated net "
            f"parent-context savings are {estimated_net_savings} tokens "
            f"({source_tokens} source tokens - "
            f"{NATIVE_READER_SUMMARY_TOKEN_BUDGET} summary tokens - "
            f"{recommendation_tokens} recommendation tokens).",
            f"File: {path}",
            profile_hint,
            "If you delegate, request a summary of at most "
            f"{NATIVE_READER_SUMMARY_TOKEN_BUDGET} tokens with relevant line ranges. "
            "The host decides whether to delegate; this estimate does not include "
            "native-agent usage or guarantee end-to-end token savings. Use targeted "
            "reads for exact details rather than retrying the full-file read.",
        )
    )
