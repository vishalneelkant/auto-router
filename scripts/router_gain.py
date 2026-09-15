#!/usr/bin/env python3

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable


SCRIPT_DIR = Path(__file__).resolve().parent
ROUTER_DIR = SCRIPT_DIR.parent
if str(ROUTER_DIR) not in sys.path:
    sys.path.insert(0, str(ROUTER_DIR))

from router.telemetry import telemetry_path as default_telemetry_path


@dataclass(frozen=True)
class ReadResult:
    events: list[dict[str, Any]]
    non_empty_lines: int
    malformed_lines: int


@dataclass(frozen=True)
class TokenRecord:
    profile: str
    model: str
    cache_hit: bool | None
    source_tokens: float
    worker_input_tokens: float
    worker_output_tokens: float
    returned_summary_tokens: float

    @property
    def primary_context_avoided(self) -> float:
        return max(self.source_tokens - self.returned_summary_tokens, 0)

    @property
    def worker_processing_tokens(self) -> float:
        return self.worker_input_tokens + self.worker_output_tokens

    @property
    def end_to_end_routed_tokens(self) -> float:
        return self.worker_processing_tokens + self.returned_summary_tokens

    @property
    def net_tokens_saved(self) -> float:
        return self.source_tokens - self.end_to_end_routed_tokens


def metrics_path() -> Path:
    configured = os.getenv("COPILOT_ROUTER_METRICS_FILE")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".copilot-router" / "metrics.jsonl"


def read_events_with_stats(path: Path) -> ReadResult:
    if not path.exists():
        return ReadResult([], 0, 0)

    events: list[dict[str, Any]] = []
    non_empty_lines = 0
    malformed_lines = 0
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        non_empty_lines += 1
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            malformed_lines += 1
            continue
        if isinstance(event, dict):
            events.append(event)
        else:
            malformed_lines += 1
    return ReadResult(events, non_empty_lines, malformed_lines)


def read_events(path: Path) -> list[dict[str, Any]]:
    return read_events_with_stats(path).events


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


def _first_number(event: dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key in event:
            value = _number_value(event.get(key))
            if value is not None:
                return value
    return None


def _first_present(event: dict[str, Any], *keys: str) -> object | None:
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
    event: dict[str, Any],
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
    events: list[dict[str, Any]],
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


def _sum_numeric(events: Iterable[dict[str, Any]], *keys: str) -> float:
    total = 0.0
    for event in events:
        value = _first_number(event, *keys)
        if value is not None:
            total += value
    return total


def _average_duration_ms(events: list[dict[str, Any]]) -> tuple[float | None, int]:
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
            number = _first_number(event, key)
            if number is None:
                continue
            if key.endswith("_seconds"):
                number *= 1000.0
            total += number
            samples += 1
            break
    return (total / samples, samples) if samples else (None, 0)


def _parse_timestamp(value: object) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = dt.datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def parse_since(value: str) -> dt.datetime:
    normalized = value.strip().lower()
    now = dt.datetime.now(dt.timezone.utc)
    if len(normalized) > 1 and normalized[:-1].isdigit():
        amount = int(normalized[:-1])
        if normalized[-1] == "h":
            return now - dt.timedelta(hours=amount)
        if normalized[-1] == "d":
            return now - dt.timedelta(days=amount)
    parsed = _parse_timestamp(value)
    if parsed is None:
        raise argparse.ArgumentTypeError(
            "--since must be an ISO-8601 timestamp or a duration such as 24h or 7d."
        )
    return parsed


def filter_events(
    events: list[dict[str, Any]],
    *,
    profile: str | None = None,
    since: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for event in events:
        event_profile = str(
            _first_present(event, "profile", "operation", "route") or ""
        )
        if profile and event_profile != profile:
            continue
        if since is not None:
            timestamp = _parse_timestamp(event.get("timestamp"))
            if timestamp is None or timestamp < since:
                continue
        filtered.append(event)
    return filtered


def normalize_token_record(event: dict[str, Any]) -> TokenRecord | None:
    source = _first_number(event, "estimated_source_tokens", "source_tokens")
    if source is None:
        return None

    cache_hit = _boolean_field(
        event,
        "cache_hit",
        "cache_result",
        "cache_state",
        true_values={"hit", "cache_hit", "cached"},
        false_values={"miss", "cache_miss", "uncached"},
    )
    worker_input = _first_number(event, "worker_input_tokens")
    worker_output = _first_number(event, "worker_output_tokens")
    if cache_hit:
        worker_input = 0 if worker_input is None else worker_input
        worker_output = 0 if worker_output is None else worker_output
    if worker_input is None or worker_output is None:
        return None

    returned = _first_number(
        event,
        "returned_summary_tokens",
        "summary_tokens",
        "primary_output_tokens",
    )
    if returned is None:
        primary_saved = _first_number(event, "estimated_primary_tokens_saved")
        if primary_saved is not None:
            returned = max(source - primary_saved, 0)
    if returned is None:
        return None

    return TokenRecord(
        profile=str(_first_present(event, "profile", "operation", "route") or "unknown"),
        model=str(event.get("model") or "unknown"),
        cache_hit=cache_hit,
        source_tokens=source,
        worker_input_tokens=worker_input,
        worker_output_tokens=worker_output,
        returned_summary_tokens=returned,
    )


def _token_totals(records: list[TokenRecord]) -> dict[str, float | int | None]:
    if not records:
        return {
            "records": 0,
            "source_tokens": None,
            "worker_input_tokens": None,
            "worker_output_tokens": None,
            "returned_summary_tokens": None,
            "primary_context_avoided": None,
            "primary_reduction_percent": None,
            "worker_processing_tokens": None,
            "end_to_end_routed_tokens": None,
            "net_tokens_saved": None,
            "net_savings_percent": None,
        }

    source = sum(record.source_tokens for record in records)
    worker_input = sum(record.worker_input_tokens for record in records)
    worker_output = sum(record.worker_output_tokens for record in records)
    returned = sum(record.returned_summary_tokens for record in records)
    primary_avoided = sum(record.primary_context_avoided for record in records)
    end_to_end = worker_input + worker_output + returned
    net_saved = source - end_to_end
    return {
        "records": len(records),
        "source_tokens": source,
        "worker_input_tokens": worker_input,
        "worker_output_tokens": worker_output,
        "returned_summary_tokens": returned,
        "primary_context_avoided": primary_avoided,
        "primary_reduction_percent": primary_avoided / source * 100 if source else None,
        "worker_processing_tokens": worker_input + worker_output,
        "end_to_end_routed_tokens": end_to_end,
        "net_tokens_saved": net_saved,
        "net_savings_percent": net_saved / source * 100 if source else None,
    }


def _group_token_records(
    records: list[TokenRecord],
    attribute: str,
) -> dict[str, dict[str, float | int | None]]:
    groups: dict[str, list[TokenRecord]] = defaultdict(list)
    for record in records:
        groups[str(getattr(record, attribute))].append(record)
    return {
        name: _token_totals(group_records)
        for name, group_records in sorted(groups.items())
    }


def build_report(
    events: list[dict[str, Any]],
    *,
    source_file: Path,
    read_result: ReadResult,
) -> dict[str, Any]:
    records = [
        record
        for event in events
        if (record := normalize_token_record(event)) is not None
    ]
    success_count, success_samples = _count_boolean(
        events,
        "success",
        "route_success",
        "route_result_success",
        true_values={"success", "succeeded", "ok", "passed", "complete", "completed"},
        false_values={"failure", "failed", "error", "rejected", "invalid"},
    )
    fallback_count, fallback_samples = _count_boolean(
        events,
        "fallback_used",
        "used_fallback",
        "fallback",
        true_values={"fallback", "fallback_used", "used_fallback"},
        false_values={"primary", "primary_only", "miss", "missed"},
    )
    cache_hit_count, cache_samples = _count_boolean(
        events,
        "cache_hit",
        "cache_result",
        "cache_state",
        true_values={"hit", "cache_hit", "cached", "cache_hit_success"},
        false_values={"miss", "cache_miss", "uncached"},
    )
    validation_failure_count, validation_samples = _count_boolean(
        events,
        "validation_failed",
        "validation_error",
        "validation_status",
        true_values={"failed", "failure", "invalid", "rejected", "error"},
        false_values={"passed", "pass", "success", "valid", "ok"},
    )
    average_duration_ms, duration_samples = _average_duration_ms(events)

    uncached_by_profile: dict[str, list[TokenRecord]] = defaultdict(list)
    cached_records = [record for record in records if record.cache_hit is True]
    for record in records:
        if record.cache_hit is False:
            uncached_by_profile[record.profile].append(record)
    cache_estimates = []
    for record in cached_records:
        comparable = uncached_by_profile.get(record.profile, [])
        if comparable:
            cache_estimates.append(
                sum(item.worker_processing_tokens for item in comparable)
                / len(comparable)
            )
    cache_worker_tokens_avoided = (
        sum(cache_estimates) if cache_estimates else None
    )

    return {
        "source_file": str(source_file),
        "event_count": len(events),
        "operations": {
            "success_count": success_count,
            "success_samples": success_samples,
            "fallback_count": fallback_count,
            "fallback_samples": fallback_samples,
            "cache_hit_count": cache_hit_count,
            "cache_samples": cache_samples,
            "validation_failure_count": validation_failure_count,
            "validation_samples": validation_samples,
            "retry_total": int(
                _sum_numeric(events, "retry_count", "retries", "retry_attempts")
            ),
            "average_duration_ms": average_duration_ms,
            "duration_samples": duration_samples,
        },
        "tokens": _token_totals(records),
        "cache": {
            "token_records": len(cached_records),
            "estimated_records": len(cache_estimates),
            "estimated_worker_tokens_avoided": cache_worker_tokens_avoided,
            "basis": (
                "cache hits multiplied by average observed non-cached worker processing"
                if cache_worker_tokens_avoided is not None
                else "N/A: comparable cached and non-cached token records are required"
            ),
        },
        "by_profile": _group_token_records(records, "profile"),
        "by_model": _group_token_records(records, "model"),
        "data_quality": {
            "input_lines": read_result.non_empty_lines,
            "parsed_events": len(read_result.events),
            "malformed_lines": read_result.malformed_lines,
            "filtered_events": len(events),
            "token_records": len(records),
            "events_missing_complete_token_data": len(events) - len(records),
        },
        "estimation": {
            "characters_per_token": 4,
            "is_exact_billing_or_quota": False,
        },
    }


def _format_tokens(value: object, *, signed: bool = False) -> str:
    number = _number_value(value)
    if number is None:
        return "N/A"
    rounded = int(round(number))
    return f"{rounded:+,}" if signed else f"{rounded:,}"


def _format_percent(value: object) -> str:
    number = _number_value(value)
    return "N/A" if number is None else f"{number:.2f}%"


def _print_group(title: str, groups: dict[str, dict[str, Any]]) -> None:
    if not groups:
        return
    print()
    print(title)
    print("-" * len(title))
    for name, totals in groups.items():
        print(
            f"{name}: records={totals['records']}, "
            f"source={_format_tokens(totals['source_tokens'])}, "
            f"primary avoided={_format_tokens(totals['primary_context_avoided'])}, "
            f"net saved={_format_tokens(totals['net_tokens_saved'], signed=True)}"
        )


def print_human_report(report: dict[str, Any]) -> None:
    operations = report["operations"]
    tokens = report["tokens"]
    cache = report["cache"]
    quality = report["data_quality"]

    print("Copilot Router Gain")
    print("-------------------")
    print(f"Metrics source:                {report['source_file']}")
    print(f"Events considered:             {report['event_count']}")
    if operations["success_samples"]:
        print(
            "Success rate:                 "
            f"{operations['success_count'] / operations['success_samples'] * 100:.2f}% "
            f"({operations['success_count']}/{operations['success_samples']})"
        )
    if operations["fallback_samples"]:
        print(
            "Fallback rate:                "
            f"{operations['fallback_count'] / operations['fallback_samples'] * 100:.2f}% "
            f"({operations['fallback_count']}/{operations['fallback_samples']})"
        )
    if operations["cache_samples"]:
        print(
            "Cache hit rate:               "
            f"{operations['cache_hit_count'] / operations['cache_samples'] * 100:.2f}% "
            f"({operations['cache_hit_count']}/{operations['cache_samples']})"
        )
    if operations["validation_samples"]:
        print(f"Validation failures:          {operations['validation_failure_count']}")
    if operations["retry_total"]:
        print(f"Retries:                      {operations['retry_total']}")
    if operations["average_duration_ms"] is not None:
        print(f"Average duration:             {operations['average_duration_ms']:.1f} ms")

    print()
    print("What You Actually Saved (Primary/Parent Session)")
    print("-------------------------------------------------")
    print(f"Source tokens (would have loaded): {_format_tokens(tokens['source_tokens'])}")
    print(f"Returned summary tokens (actually loaded): {_format_tokens(tokens['returned_summary_tokens'])}")
    print(f"Primary context tokens saved:  {_format_tokens(tokens['primary_context_avoided'])}")
    print(f"Primary context reduction:     {_format_percent(tokens['primary_reduction_percent'])}")
    print(
        "This is the real, direct benefit: fewer tokens occupy your primary "
        "session's context window, leaving more room for reasoning."
    )

    print()
    print("Worker Session Cost (separate model session, not your context window)")
    print("-----------------------------------------------------------------------")
    print(f"Worker input tokens:           {_format_tokens(tokens['worker_input_tokens'])}")
    print(f"Worker output tokens:          {_format_tokens(tokens['worker_output_tokens'])}")
    print(f"Worker processing tokens:      {_format_tokens(tokens['worker_processing_tokens'])}")
    print(
        "These tokens are spent in a separate, typically cheaper worker model "
        "session. They are not deducted from your primary session's context "
        "window, so they should not be netted against primary context tokens "
        "saved as if they were the same currency."
    )

    print()
    print("Combined Token Volume (diagnostic only, not a cost or savings figure)")
    print("-----------------------------------------------------------------------")
    print(f"End-to-end routed tokens:      {_format_tokens(tokens['end_to_end_routed_tokens'])}")
    print(
        f"Combined volume vs. source:    "
        f"{_format_tokens(tokens['net_tokens_saved'], signed=True)} "
        f"({_format_percent(tokens['net_savings_percent'])})"
    )
    print(
        "This compares total tokens processed across BOTH sessions (worker + "
        "primary) against the raw source size. Because the worker model is "
        "usually billed at a much lower rate than the primary model, a negative "
        "number here does NOT mean you spent more money or lost value -- it "
        "means more total tokens were processed, mostly by the cheaper worker. "
        "Use 'Primary context tokens saved' above as the meaningful savings "
        "number; treat this section as a diagnostic, not a savings claim."
    )

    print()
    print("Cache")
    print("-----")
    print(f"Cached token records:          {cache['token_records']}")
    print(f"Cache records with baseline:   {cache['estimated_records']}")
    print(
        "Estimated worker tokens avoided: "
        f"{_format_tokens(cache['estimated_worker_tokens_avoided'])}"
    )
    print(f"Basis: {cache['basis']}")

    _print_group("By Profile", report["by_profile"])
    _print_group("By Model", report["by_model"])

    print()
    print("Data Quality")
    print("------------")
    print(f"Parsed events:                 {quality['parsed_events']}")
    print(f"Malformed lines:               {quality['malformed_lines']}")
    print(f"Complete token records:        {quality['token_records']}")
    print(
        "Events without token totals:   "
        f"{quality['events_missing_complete_token_data']}"
    )
    print("Note: token values are estimates at approximately 4 characters per token.")
    print("They are not exact Copilot billing, quota, or tokenizer measurements.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Explain Copilot Router token usage and estimated savings."
    )
    parser.add_argument("--metrics-file", type=Path, default=metrics_path())
    parser.add_argument("--profile", help="Include only one profile/operation/route.")
    parser.add_argument(
        "--since",
        type=parse_since,
        help="Include events since an ISO-8601 timestamp or duration such as 24h or 7d.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    events_file = args.metrics_file
    if not events_file.exists():
        telemetry_file = default_telemetry_path()
        if telemetry_file.exists():
            events_file = telemetry_file

    read_result = read_events_with_stats(events_file)
    if not read_result.events and not args.json:
        print(f"No metrics recorded: {events_file}")
        return 0

    events = filter_events(
        read_result.events,
        profile=args.profile,
        since=args.since,
    )
    report = build_report(
        events,
        source_file=events_file,
        read_result=read_result,
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_human_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
