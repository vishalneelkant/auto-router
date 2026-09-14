#!/usr/bin/env python3

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml


SCRIPT_DIR = Path(__file__).resolve().parent
PROFILES_PATH = SCRIPT_DIR / "profiles.yaml"
SYSTEM_PROMPT = (
  "You are a worker model for GitHub Copilot Router. "
  "Follow the requested operation and return only useful, concise output."
)
# Keep the full prompt below the practical Windows command-line limit.
MAX_PROMPT_CHARS = 7000
MAX_MESSAGE_CHARS = 5000


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser(
    description="Resolve a worker profile and delegate a request."
  )
  parser.add_argument("--profile", required=True)
  parser.add_argument("--input-file", required=True)
  return parser.parse_args()


def load_profiles() -> dict:
  try:
    with PROFILES_PATH.open(encoding="utf-8") as file:
      config = yaml.safe_load(file)
  except OSError as exc:
    raise RuntimeError(f"Unable to read profiles: {PROFILES_PATH}") from exc
  except yaml.YAMLError as exc:
    raise RuntimeError(f"Invalid profile YAML: {PROFILES_PATH}") from exc

  if not isinstance(config, dict) or not isinstance(config.get("profiles"), dict):
    raise RuntimeError("Profile configuration must contain a profiles mapping.")

  return config["profiles"]


def profile_override_name(profile_name: str) -> str:
  normalized = "".join(
    character if character.isalnum() else "_" for character in profile_name
  )
  return f"COPILOT_ROUTER_{normalized.upper()}_MODEL"


def resolve_models(profile_name: str) -> tuple[dict, list[dict]]:
  profiles = load_profiles()
  profile = profiles.get(profile_name)

  if not isinstance(profile, dict):
    raise RuntimeError(f"Unknown worker profile: {profile_name}")

  models = profile.get("models")
  if not isinstance(models, list) or not models:
    raise RuntimeError(f"Profile has no models: {profile_name}")

  valid_models = [
    model
    for model in models
    if isinstance(model, dict)
    and isinstance(model.get("model"), str)
    and model["model"]
  ]

  if not valid_models:
    raise RuntimeError(f"Profile has no valid model entries: {profile_name}")

  override = os.getenv(profile_override_name(profile_name))
  if override:
    valid_models = [
      {"id": "environment", "model": override, "priority": 0}
    ] + valid_models

  ordered_models = sorted(valid_models, key=lambda item: item.get("priority", 999))
  return profile, ordered_models


def build_copilot_command(model: str, prompt: str) -> list[str]:
  copilot = shutil.which("copilot")
  if not copilot:
    raise RuntimeError(
      "Copilot CLI was not found. Install it and authenticate with `copilot login`."
    )

  return [
    copilot,
    "-s",
    "--allow-all-tools",
    "--allow-all-paths",
    "--allow-all-urls",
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


def call_model(model: str, message: str, max_output_tokens: int) -> str:
  prompt = (
    f"{SYSTEM_PROMPT}\n\n"
    f"Keep the response within approximately {max_output_tokens} output tokens.\n\n"
    f"{message}"
  )
  if len(prompt) > MAX_PROMPT_CHARS:
    raise RuntimeError(
      f"Worker prompt is {len(prompt)} characters, exceeding the "
      f"{MAX_PROMPT_CHARS}-character command-line limit. "
      "Use fewer or smaller reference files."
    )

  command = build_copilot_command(model, prompt)

  with tempfile.TemporaryDirectory(prefix="copilot-router-worker-") as work_dir:
    environment = os.environ.copy()
    environment["COPILOT_ROUTER_NESTED"] = "1"
    completed = subprocess.run(
      command,
      cwd=work_dir,
      env=environment,
      capture_output=True,
      text=True,
      timeout=120,
      check=False,
    )

  if completed.returncode != 0:
    details = (completed.stderr or completed.stdout).strip()
    raise RuntimeError(
      f"Copilot CLI failed with exit code {completed.returncode}: "
      f"{details[:1000]}"
    )

  result = completed.stdout.strip()
  if not result:
    details = (completed.stderr or completed.stdout).strip()
    raise RuntimeError(
      "Copilot CLI returned an empty response. "
      "Confirm `copilot login` is complete and that the selected model is "
      "available. "
      f"CLI details: {details[:1000] or 'none'}"
    )

  return result


def split_message(message: str) -> list[str]:
  if len(message) <= MAX_MESSAGE_CHARS:
    return [message]

  question_marker = "\nQuestion:"
  question_index = message.rfind(question_marker)
  if question_index == -1:
    corpus = message
    question = ""
  else:
    corpus = message[:question_index]
    question = message[question_index:].strip()

  chunks = [
    corpus[start:start + MAX_MESSAGE_CHARS]
    for start in range(0, len(corpus), MAX_MESSAGE_CHARS)
  ]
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
    for chunk_index, chunk in enumerate(message_chunks, start=1):
      for index, model_entry in enumerate(models):
        try:
          results.append(
            call_model(
              model_entry["model"],
              chunk,
              max_output_tokens,
            )
          )
          print(
            f"[copilot-router: profile={args.profile} "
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
            f"[copilot-router: model={model_entry['model']} failed; "
            "trying fallback]",
            file=sys.stderr,
          )

    print("\n\n".join(results))
    return 0
  except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
    print(f"Error: {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
  raise SystemExit(main())