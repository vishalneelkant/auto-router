from __future__ import annotations

import os
import shutil
from pathlib import Path


def _is_windows() -> bool:
  return os.name == "nt"


def resolve_claude_launcher() -> list[str]:
  claude = shutil.which("claude")
  if not claude:
    raise RuntimeError(
      "Claude Code CLI (`claude`) was not found on PATH. Install Claude Code "
      "from https://code.claude.com/docs/en/setup and ensure `claude` is "
      "available on PATH."
    )

  if not _is_windows() or Path(claude).suffix.lower() not in {".cmd", ".bat"}:
    return [claude]

  node = shutil.which("node")
  cli_script = (
    Path(claude).resolve().parent
    / "node_modules"
    / "@anthropic-ai"
    / "claude-code"
    / "cli.js"
  )
  if node and cli_script.is_file():
    return [node, str(cli_script)]

  raise RuntimeError(
    "Claude Code was found as a Windows command launcher, but its Node.js "
    "entry point could not be resolved. Ensure Node.js is on PATH and "
    "reinstall Claude Code."
  )


def build_claude_command(model: str, prompt: str) -> list[str]:
  return resolve_claude_launcher() + [
    "--safe-mode",
    "--tools",
    "",
    "--disallowedTools",
    "mcp__*",
    "--output-format",
    "text",
    "--model",
    model,
    "-p",
    prompt,
  ]


def validate_worker_output(output: str) -> str:
  result = output.strip()
  if not result:
    raise RuntimeError(
      "Claude Code returned an empty response. Confirm Claude Code is "
      "authenticated and that the selected model is available."
    )

  normalized = result.casefold()
  startup_markers = (
    "welcome to claude code",
    "how can i help you today",
    "what would you like to work on",
    "provide the operation to perform",
  )
  if any(marker in normalized for marker in startup_markers):
    raise RuntimeError(
      "Claude Code returned startup text instead of processing the worker "
      "request."
    )

  return result
