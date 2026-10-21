from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contracts import SCHEMA_VERSION


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
ROUTER_CLI = PLUGIN_ROOT / "router" / "cli.py"
HOOK_EXECUTION_TIMEOUT_SECONDS = 145
GENERIC_READ_QUESTION = (
    "Return a compact outline: one line per key declaration or section as "
    "'L<start>-L<end> <name>: <purpose>', then any important caveats. "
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


def run_read_handoff(event_json: str, *, worker_backend: str) -> HookHandoff:
    if worker_backend not in SUPPORTED_BACKENDS:
        raise HookHandoffError(f"Unsupported worker backend: {worker_backend}")

    command = [
        sys.executable,
        str(ROUTER_CLI),
        "execute",
        "--request-file",
        "-",
        "--question",
        GENERIC_READ_QUESTION,
        "--worker-backend",
        worker_backend,
    ]
    try:
        completed = subprocess.run(
            command,
            input=event_json,
            capture_output=True,
            text=True,
            timeout=HOOK_EXECUTION_TIMEOUT_SECONDS,
            check=False,
            cwd=Path.cwd(),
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
