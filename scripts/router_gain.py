#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
ROUTER_DIR = SCRIPT_DIR.parent
if str(ROUTER_DIR) not in sys.path:
  sys.path.insert(0, str(ROUTER_DIR))

from router.telemetry import telemetry_path as default_telemetry_path


def metrics_path() -> Path:
  configured = os.getenv("COPILOT_ROUTER_METRICS_FILE")
  if configured:
    return Path(configured).expanduser()
  return Path.home() / ".copilot-router" / "metrics.jsonl"


def read_events(path: Path) -> list[dict]:
  if not path.exists():
    return []
  events = []
  for line in path.read_text(encoding="utf-8").splitlines():
    if not line.strip():
      continue
    try:
      event = json.loads(line)
    except json.JSONDecodeError:
      continue
    if isinstance(event, dict):
      events.append(event)
  return events


def _number_value(value: object) -> float | None:
  if isinstance(value, bool) or value is None:
    return None
  if isinstance(value, (int, float)):
    return float(value)
  if isinstance(value, str):
    try:
      return float(value)
    except ValueError:
      return None
  return None


def _has_any(event: dict, *keys: str) -> bool:
  return any(key in event for key in keys)


def _first_present(event: dict, *keys: str) -> object | None:
  for key in keys:
    if key in event:
      return event.get(key)
  return None


def _boolean_from_value(
  value: object,
  *,
  true_values: set[str] | None = None,
  false_values: set[str] | None = None,
) -> bool | None:
  if isinstance(value, bool):
    return value
  if isinstance(value, (int, float)) and not isinstance(value, bool):
    return bool(value)
  if isinstance(value, str):
    normalized = value.strip().lower()
    if true_values and normalized in true_values:
      return True
    if false_values and normalized in false_values:
      return False
    if normalized in {"1", "true", "yes", "y", "on"}:
      return True
    if normalized in {"0", "false", "no", "n", "off"}:
      return False
  return None


def _boolean_field(
  event: dict,
  *keys: str,
  true_values: set[str] | None = None,
  false_values: set[str] | None = None,
) -> bool | None:
  value = _first_present(event, *keys)
  if value is None:
    return None
  return _boolean_from_value(
    value,
    true_values=true_values,
    false_values=false_values,
  )


def _count_boolean(
  events: list[dict],
  *keys: str,
  true_values: set[str] | None = None,
  false_values: set[str] | None = None,
) -> tuple[int, int]:
  truthy = 0
  samples = 0
  for event in events:
    value = _boolean_field(
      event,
      *keys,
      true_values=true_values,
      false_values=false_values,
    )
    if value is None:
      continue
    samples += 1
    if value:
      truthy += 1
  return truthy, samples


def _sum_numeric(events: list[dict], *keys: str) -> float:
  total = 0.0
  for event in events:
    value = _first_present(event, *keys)
    number = _number_value(value)
    if number is not None:
      total += number
  return total


def _average_duration_ms(events: list[dict]) -> tuple[float | None, int]:
  total = 0.0
  samples = 0
  for event in events:
    for key in (
      "duration_ms",
      "elapsed_ms",
      "latency_ms",
      "duration_seconds",
      "elapsed_seconds",
    ):
      if key not in event:
        continue
      number = _number_value(event.get(key))
      if number is None:
        continue
      if key.endswith("_seconds"):
        number *= 1000.0
      total += number
      samples += 1
      break
  if not samples:
    return None, 0
  return total / samples, samples


def main() -> int:
  parser = argparse.ArgumentParser(description="Summarize Copilot Router token estimates.")
  parser.add_argument("--metrics-file", type=Path, default=metrics_path())
  args = parser.parse_args()
  events_file = args.metrics_file
  if not events_file.exists():
    telemetry_file = default_telemetry_path()
    if telemetry_file.exists():
      events_file = telemetry_file

  events = read_events(events_file)
  if not events:
    print(f"No metrics recorded: {events_file}")
    return 0

  total_source = int(_sum_numeric(events, "estimated_source_tokens"))
  total_worker = int(
    _sum_numeric(events, "worker_input_tokens") + _sum_numeric(events, "worker_output_tokens")
  )
  total_primary_saved = int(
    _sum_numeric(events, "estimated_primary_tokens_saved")
  )
  total_change = int(_sum_numeric(events, "estimated_total_token_change"))
  savings_percent = total_primary_saved / total_source * 100 if total_source else 0
  route_count = len(events)

  success_count, success_samples = _count_boolean(
    events,
    "success",
    "route_success",
    "route_result_success",
    true_values={"success", "succeeded", "ok", "passed", "complete", "completed"},
    false_values={"failure", "failed", "error", "rejected", "invalid", "false", "no", "off"},
  )
  fallback_count, fallback_samples = _count_boolean(
    events,
    "fallback_used",
    "used_fallback",
    "fallback",
    true_values={"fallback", "fallback_used", "used_fallback"},
    false_values={"primary", "primary_only", "false", "no", "off", "miss", "missed"},
  )
  cache_hit_count, cache_samples = _count_boolean(
    events,
    "cache_hit",
    "cache_result",
    "cache_state",
    true_values={"hit", "cache_hit", "cached", "true", "cache_hit_success"},
    false_values={"miss", "cache_miss", "false", "no", "off", "uncached"},
  )
  validation_failure_count, validation_samples = _count_boolean(
    events,
    "validation_failed",
    "validation_error",
    "validation_status",
    true_values={"failed", "failure", "invalid", "rejected", "error"},
    false_values={"passed", "pass", "success", "valid", "ok", "false", "no", "off"},
  )
  retry_total = int(
    _sum_numeric(events, "retry_count", "retries", "retry_attempts")
  )
  average_duration_ms, duration_samples = _average_duration_ms(events)

  print("Copilot Router Usage")
  print("--------------------")
  print(f"Delegations:                  {len(events)}")
  print(f"Routes:                       {route_count}")
  if success_samples:
    success_rate = success_count / success_samples * 100 if success_samples else 0
    print(f"Success rate:                 {success_rate:.2f}% ({success_count}/{success_samples})")
  if fallback_samples:
    fallback_rate = fallback_count / fallback_samples * 100 if fallback_samples else 0
    print(f"Fallback rate:                {fallback_rate:.2f}% ({fallback_count}/{fallback_samples})")
  if cache_samples:
    cache_hit_rate = cache_hit_count / cache_samples * 100 if cache_samples else 0
    print(f"Cache hit rate:               {cache_hit_rate:.2f}% ({cache_hit_count}/{cache_samples})")
  if validation_samples:
    print(f"Validation failures:          {validation_failure_count}")
  if retry_total:
    print(f"Retries:                      {retry_total}")
  if duration_samples and average_duration_ms is not None:
    print(f"Average duration:             {average_duration_ms:.1f} ms")
  print(f"Estimated source tokens:      {total_source:,}")
  print(f"Estimated worker tokens:      {total_worker:,}")
  print(f"Estimated primary saved:      {total_primary_saved:,}")
  print(f"Estimated primary reduction:  {savings_percent:.2f}%")
  print(f"Estimated total token change: {total_change:+,}")
  print("Note: estimates use approximately 4 characters per token.")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())