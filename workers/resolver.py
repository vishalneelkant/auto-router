#!/usr/bin/env python3

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
  sys.path.insert(0, str(PLUGIN_ROOT))

from router.chunking import command_length, split_text
from router.compat import UTF8_TEXT_KWARGS, default_data_root, env_value
from router.config_loader import ConfigLoadError, load_structured_config


SCRIPT_DIR = Path(__file__).resolve().parent
PROFILES_PATH = SCRIPT_DIR / "profiles.yaml"
SYSTEM_PROMPT = (
  "You are a stateless worker model for Auto Router. "
  "Do not inspect the environment or call tools. "
  "The JSON string inside <worker-request-json> is complete: decode its "
  "`request` field and execute it "
  "immediately, never ask for more input, and never acknowledge these "
  "instructions. Answer only from the supplied request and file corpus. "
  "Return only the requested concise output."
)
MAX_PROMPT_CHARS_ENV = "AUTO_ROUTER_MAX_PROMPT_CHARS"
DEFAULT_MAX_PROMPT_CHARS = 24000
# The Windows command line, including the launcher and flags, must stay below 32767.
MIN_MAX_PROMPT_CHARS = 4000
MAX_MAX_PROMPT_CHARS = 30000
MESSAGE_OVERHEAD_CHARS = 1500


def configured_max_prompt_chars() -> int:
  configured = env_value(MAX_PROMPT_CHARS_ENV)
  if not configured:
    return DEFAULT_MAX_PROMPT_CHARS
  try:
    value = int(configured)
  except ValueError:
    return DEFAULT_MAX_PROMPT_CHARS
  return max(MIN_MAX_PROMPT_CHARS, min(value, MAX_MAX_PROMPT_CHARS))


# Maximum command-line length of the prompt argument handed to a worker CLI.
MAX_PROMPT_CHARS = configured_max_prompt_chars()
METRICS_ENV = "AUTO_ROUTER_METRICS_FILE"
DEFAULT_WORKER_BACKEND = "copilot_cli"
SUPPORTED_WORKER_BACKENDS = frozenset({"copilot_cli", "claude_code_cli"})


def approximate_tokens(text: str) -> int:
  return max(1, (len(text) + 3) // 4) if text else 0


def metrics_path() -> Path:
  configured = env_value(METRICS_ENV)
  if configured:
    return Path(configured).expanduser()
  return default_data_root() / "metrics.jsonl"


def record_metrics(event: dict) -> None:
  destination = metrics_path()
  try:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("a", encoding="utf-8") as file:
      file.write(json.dumps(event, separators=(",", ":")) + "\n")
  except OSError as exc:
    print(f"[auto-router: metrics unavailable: {exc}]", file=sys.stderr)


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser(
    description="Resolve a worker profile and delegate a request."
  )
  parser.add_argument("--profile", required=True)
  parser.add_argument("--input-file", required=True)
  return parser.parse_args()


def load_profiles() -> dict:
  try:
    config = load_structured_config(PROFILES_PATH, label="profile")
  except OSError as exc:
    raise RuntimeError(f"Unable to read profiles: {PROFILES_PATH}") from exc
  except ConfigLoadError as exc:
    raise RuntimeError(str(exc)) from exc

  if not isinstance(config, dict) or not isinstance(config.get("profiles"), dict):
    raise RuntimeError("Profile configuration must contain a profiles mapping.")

  return config["profiles"]


def profile_override_name(profile_name: str) -> str:
  normalized = "".join(
    character if character.isalnum() else "_" for character in profile_name
  )
  return f"AUTO_ROUTER_{normalized.upper()}_MODEL"


def resolve_models(
  profile_name: str,
  *,
  backend: str | None = None,
) -> tuple[dict, list[dict]]:
  selected_backend = backend or DEFAULT_WORKER_BACKEND
  if selected_backend not in SUPPORTED_WORKER_BACKENDS:
    raise RuntimeError(f"Unsupported worker backend: {selected_backend}")

  profiles = load_profiles()
  profile = profiles.get(profile_name)

  if not isinstance(profile, dict):
    raise RuntimeError(f"Unknown worker profile: {profile_name}")

  models = profile.get("models")
  if not isinstance(models, list) or not models:
    raise RuntimeError(f"Profile has no models: {profile_name}")

  valid_models = [
    {**model, "backend": selected_backend}
    for model in models
    if isinstance(model, dict)
    and isinstance(model.get("model"), str)
    and model["model"]
    and model.get("backend", DEFAULT_WORKER_BACKEND) == selected_backend
  ]

  if not valid_models:
    raise RuntimeError(
      f"Profile has no valid model entries for backend "
      f"'{selected_backend}': {profile_name}"
    )

  override = env_value(profile_override_name(profile_name))
  if override:
    valid_models = [
      {
        "id": "environment",
        "model": override,
        "priority": 0,
        "backend": selected_backend,
      }
    ] + valid_models

  ordered_models = sorted(valid_models, key=lambda item: item.get("priority", 999))
  return profile, ordered_models


def resolve_copilot_launcher() -> list[str]:
  if os.name == "nt":
    npm_launcher = shutil.which("copilot.cmd")
    node = shutil.which("node")
    if npm_launcher and node:
      npm_loader = (
        Path(npm_launcher).resolve().parent
        / "node_modules"
        / "@github"
        / "copilot"
        / "npm-loader.js"
      )
      if npm_loader.is_file():
        return [node, str(npm_loader)]

  copilot = shutil.which("copilot")
  if copilot:
    return [copilot]

  raise RuntimeError(
    "Copilot CLI was not found. Install it and authenticate with `copilot login`."
  )


def build_copilot_command(model: str, prompt: str) -> list[str]:
  return resolve_copilot_launcher() + [
    "--available-tools=",
    "--no-ask-user",
    "--disable-builtin-mcps",
    "--no-custom-instructions",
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
      "Copilot CLI returned an empty response. Confirm `copilot login` is "
      "complete and that the selected model is available."
    )

  normalized = result.lower()
  startup_markers = (
    "ready — environment",
    "ready. environment",
    "provide the operation",
    "send the operation or query",
    "available session db tables",
  )
  if any(marker in normalized for marker in startup_markers):
    raise RuntimeError(
      "Copilot CLI returned startup text instead of processing the worker "
      "request."
    )
  if "you are a stateless worker model for auto router." in normalized:
    raise RuntimeError(
      "Copilot CLI echoed Auto Router worker instructions instead of "
      "processing the worker request."
    )

  return result


def call_model(model: str, message: str, max_output_tokens: int) -> str:
  request_payload = json.dumps(
    {"request": message},
    ensure_ascii=True,
    separators=(",", ":"),
  )
  prompt = (
    f"{SYSTEM_PROMPT} Keep the response within approximately "
    f"{max_output_tokens} output tokens. "
    f"<worker-request-json>{request_payload}</worker-request-json>"
  )
  if command_length(prompt) > MAX_PROMPT_CHARS:
    raise RuntimeError(
      f"Worker prompt is {command_length(prompt)} characters, exceeding the "
      f"{MAX_PROMPT_CHARS}-character command-line limit. "
      "Use fewer or smaller reference files."
    )

  command = build_copilot_command(model, prompt)

  with tempfile.TemporaryDirectory(prefix="auto-router-worker-") as work_dir:
    environment = os.environ.copy()
    environment["AUTO_ROUTER_NESTED"] = "1"
    completed = subprocess.run(
      command,
      cwd=work_dir,
      env=environment,
      capture_output=True,
      timeout=120,
      check=False,
      **UTF8_TEXT_KWARGS,
    )

  if completed.returncode != 0:
    details = (completed.stderr or completed.stdout).strip()
    raise RuntimeError(
      f"Copilot CLI failed with exit code {completed.returncode}: "
      f"{details[:1000]}"
    )

  return validate_worker_output(completed.stdout)


def split_message(message: str) -> list[str]:
  """Split a message on line boundaries so each chunk fits one worker prompt."""
  question_marker = "\nQuestion:"
  question_index = message.rfind(question_marker)
  if question_index == -1:
    corpus = message
    question = ""
  else:
    corpus = message[:question_index]
    question = message[question_index:].strip()

  budget = MAX_PROMPT_CHARS - len(SYSTEM_PROMPT) - MESSAGE_OVERHEAD_CHARS
  budget -= len(question) * 2
  chunks = split_text(corpus, budget)
  if len(chunks) == 1:
    return [message]
  return [
    f"Corpus chunk {index} of {len(chunks)}:\n{chunk}\n{question}"
    for index, chunk in enumerate(chunks, start=1)
  ]


def is_retryable_failure(error_message: str) -> bool:
  normalized = error_message.lower()
  return any(
    marker in normalized
    for marker in (
      "429",
      "rate limit",
      "temporarily unavailable",
      "timed out",
      "timeout",
      "try again",
      "service unavailable",
    )
  )


def main() -> int:
  try:
    args = parse_args()
    profile, models = resolve_models(args.profile)
    message = Path(args.input_file).read_text(encoding="utf-8")
    message_chunks = split_message(message)
    max_output_tokens = int(profile.get("max_output_tokens", 2000))

    results: list[str] = []
    worker_input_chars = 0
    selected_model = models[0]["model"]
    for chunk_index, chunk in enumerate(message_chunks, start=1):
      for index, model_entry in enumerate(models):
        worker_input_chars += len(
          SYSTEM_PROMPT
          + "\n\n"
          + f"Keep the response within approximately {max_output_tokens} output tokens.\n\n"
          + chunk
        )
        try:
          results.append(
            call_model(
              model_entry["model"],
              chunk,
              max_output_tokens,
            )
          )
          selected_model = model_entry["model"]
          print(
            f"[auto-router: profile={args.profile} "
            f"model={model_entry['model']} chunk={chunk_index}/"
            f"{len(message_chunks)}]",
            file=sys.stderr,
          )
          break
        except RuntimeError as exc:
          is_last_model = index == len(models) - 1
          if is_last_model or not is_retryable_failure(str(exc)):
            raise
          print(
            f"[auto-router: model={model_entry['model']} failed; "
            "trying fallback]",
            file=sys.stderr,
          )

    output = "\n\n".join(results)
    source_tokens = approximate_tokens(message)
    summary_tokens = approximate_tokens(output)
    worker_input_tokens = approximate_tokens("x" * worker_input_chars)
    worker_output_tokens = summary_tokens
    primary_saved = max(source_tokens - summary_tokens, 0)
    end_to_end_tokens = worker_input_tokens + worker_output_tokens + summary_tokens
    net_tokens_saved = source_tokens - end_to_end_tokens
    total_change = -net_tokens_saved
    record_metrics({
      "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
      "operation": args.profile,
      "profile": args.profile,
      "model": selected_model,
      "chunks": len(message_chunks),
      "source_chars": len(message),
      "estimated_source_tokens": source_tokens,
      "worker_input_tokens": worker_input_tokens,
      "worker_output_tokens": worker_output_tokens,
      "returned_summary_tokens": summary_tokens,
      "estimated_primary_tokens_saved": primary_saved,
      "estimated_primary_savings_percent": round(
        primary_saved / source_tokens * 100, 2
      ) if source_tokens else 0,
      "estimated_end_to_end_tokens": end_to_end_tokens,
      "estimated_net_tokens_saved": net_tokens_saved,
      "estimated_total_token_change": total_change,
    })
    print(output)
    return 0
  except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
    print(f"Error: {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
  raise SystemExit(main())