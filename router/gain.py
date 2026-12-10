#!/usr/bin/env python3

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .compat import default_data_root, env_value
from .config_loader import ConfigLoadError, load_structured_config
from .telemetry import telemetry_path as default_telemetry_path


DEFAULT_PRICING_FILE = Path(__file__).resolve().parent.parent / "config" / "model_pricing.yaml"
_METRICS_ENV = "AUTO_ROUTER_METRICS_FILE"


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
    parent_model: str | None = None
    operation: str = "unknown"
    worker_cache_read_tokens: float = 0
    worker_cache_write_tokens: float = 0
    parent_cache_read_tokens: float = 0
    parent_cache_write_tokens: float = 0
    parent_model_measured: bool = False
    direct_input_tokens: float | None = None
    direct_output_tokens: float | None = None
    parent_review_input_tokens: float | None = None
    parent_application_output_tokens: float | None = None
    comparison_basis: str | None = None

    @property
    def is_generation(self) -> bool:
        return self.profile == "bulk-writer" or self.operation == "generate"

    @property
    def has_generation_comparison(self) -> bool:
        return self.comparison_basis == "matched_generation" and all(
            value is not None and math.isfinite(value) and value >= 0
            for value in (
                self.direct_input_tokens,
                self.direct_output_tokens,
                self.parent_review_input_tokens,
                self.parent_application_output_tokens,
            )
        )

    @property
    def primary_context_avoided(self) -> float | None:
        if self.is_generation:
            return None
        return max(self.source_tokens - self.returned_summary_tokens, 0)

    @property
    def worker_processing_tokens(self) -> float:
        return self.worker_input_tokens + self.worker_output_tokens

    @property
    def end_to_end_routed_tokens(self) -> float:
        return self.worker_processing_tokens + self.returned_summary_tokens

    @property
    def net_tokens_saved(self) -> float | None:
        if self.is_generation:
            return None
        return self.source_tokens - self.end_to_end_routed_tokens


@dataclass(frozen=True)
class ModelPricing:
    input: float
    output: float
    cache_read: float
    cache_write: float


@dataclass(frozen=True)
class PricingCatalog:
    models: dict[str, ModelPricing]
    source_file: Path
    unit: str
    baseline_model: str | None = None
    aliases: dict[str, str] = field(default_factory=dict)

    def get(self, model: str | None) -> ModelPricing | None:
        name = model or ""
        return self.models.get(self.aliases.get(name, name))


def metrics_path() -> Path:
    configured = env_value(_METRICS_ENV)
    if configured:
        return Path(configured).expanduser()
    return default_data_root() / "metrics.jsonl"


def load_pricing(path: Path) -> PricingCatalog:
    try:
        raw = load_structured_config(path, label="pricing")
    except FileNotFoundError as exc:
        raise ValueError(f"Pricing file not found: {path}") from exc
    except ConfigLoadError as exc:
        raise ValueError(str(exc)) from exc

    if not isinstance(raw, dict) or not isinstance(raw.get("models"), dict):
        raise ValueError("Pricing file must contain a 'models' mapping.")
    baseline_model = raw.get("baseline_model")
    if not isinstance(baseline_model, str) or not baseline_model.strip():
        raise ValueError("Pricing file must contain a non-empty 'baseline_model'.")
    baseline_model = baseline_model.strip()
    models: dict[str, ModelPricing] = {}
    for name, values in raw["models"].items():
        if not isinstance(name, str) or not isinstance(values, dict):
            raise ValueError("Each pricing model must contain a mapping.")
        rates: dict[str, float] = {}
        for field in ("input", "output", "cache_read", "cache_write"):
            value = _number_value(values.get(field))
            if value is None or value < 0:
                raise ValueError(f"Invalid {field} rate for model {name}.")
            rates[field] = value
        models[name] = ModelPricing(**rates)
    if baseline_model not in models:
        raise ValueError(
            f"Pricing baseline model is not configured: {baseline_model}."
        )
    raw_aliases = raw.get("aliases") or {}
    if not isinstance(raw_aliases, dict):
        raise ValueError("Pricing 'aliases' must be a mapping.")
    aliases: dict[str, str] = {}
    for alias, target in raw_aliases.items():
        if (
            not isinstance(alias, str)
            or not alias.strip()
            or alias in models
            or not isinstance(target, str)
            or target not in models
        ):
            raise ValueError(f"Pricing alias {alias} must map to a configured model.")
        aliases[alias] = target
    return PricingCatalog(
        models=models,
        source_file=path,
        unit=str(raw.get("unit") or "credits_per_million_tokens"),
        baseline_model=baseline_model,
        aliases=aliases,
    )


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


def _is_writer_event(event: dict[str, Any]) -> bool:
    return (
        event.get("profile") == "bulk-writer"
        or event.get("route") == "bulk-writer"
        or event.get("operation") == "generate"
    )


def _writer_lifecycle_snapshot(event: dict[str, Any]) -> dict[str, Any]:
    return {
        key: event[key]
        for key in (
            "request_id", "operation_id", "artifact_id", "receipt_id",
            "event_type", "profile", "route", "operation",
            "route_status", "worker_backend", "success", "cache_hit", "validation_failed",
            "fallback_used", "source",
        )
        if key in event
    }


def merge_events(
    metrics_events: list[dict[str, Any]],
    telemetry_events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge metrics and telemetry events by request_id.

    Metrics events carry token accounting; telemetry events carry operational
    metadata (duration_ms, fallback_used, retry counts). Merging both onto the
    same row lets build_report() report cost and health together. Redacted writer
    lifecycle snapshots retain recommendations/attempts/results without creating
    additional token-accounting rows.
    """
    by_id: dict[str, dict[str, Any]] = {}
    no_id: list[dict[str, Any]] = []
    writer_lifecycle: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for event in [*telemetry_events, *metrics_events]:
        rid = event.get("request_id")
        if rid:
            writer_lifecycle[str(rid)].extend(event.get("_writer_lifecycle", []))
            if _is_writer_event(event):
                writer_lifecycle[str(rid)].append(_writer_lifecycle_snapshot(event))

    for event in telemetry_events:
        rid = event.get("request_id")
        if rid:
            if writer_lifecycle.get(str(rid)):
                existing = by_id.setdefault(str(rid), {})
                existing.update(event)
            else:
                by_id[str(rid)] = dict(event)
        else:
            no_id.append(event)

    for event in metrics_events:
        rid = event.get("request_id")
        if rid:
            existing = by_id.get(str(rid), {})
            existing.update(event)
            by_id[str(rid)] = existing
        else:
            no_id.append(event)

    for rid, lifecycle in writer_lifecycle.items():
        if lifecycle:
            by_id[rid]["_writer_lifecycle"] = lifecycle

    return list(by_id.values()) + no_id


def _writer_usage(events: list[dict[str, Any]]) -> dict[str, Any]:
    requests: dict[str, set[str]] = defaultdict(set)
    for index, event in enumerate(events):
        lifecycle = event.get("_writer_lifecycle", [])
        observations = lifecycle if lifecycle else [event]
        for observation in observations:
            if not _is_writer_event(observation):
                continue
            rid = str(
                observation.get("request_id") or event.get("request_id") or f"row:{index}"
            )
            states = requests[rid]
            event_type = observation.get("event_type")
            if event_type == "profile_recommendation":
                states.add("recommended")
                continue
            if event_type == "route_attempt":
                states.add("attempted")
                continue
            if event_type == "writer_staged":
                states.add("staged")
                continue
            if event_type == "writer_previewed":
                states.add("previewed")
                continue
            if event_type == "writer_approved":
                states.add("approved")
                continue
            if event_type == "writer_applied":
                states.add("applied")
                continue
            if event_type == "writer_rejected":
                states.add("rejected")
                continue
            if event_type == "writer_prepared":
                states.add("prepared")
                continue
            legacy_metrics = (
                not event_type and normalize_token_record(event) is not None
            )
            if event_type != "route_result" and not legacy_metrics:
                continue
            states.add("attempted")
            route_status = observation.get("route_status")
            validation_failed = _boolean_field(observation, "validation_failed") is True
            fallback = route_status == "fallback" or _boolean_field(
                observation, "fallback_used"
            ) is True
            if validation_failed:
                states.add("validation_failed")
            if fallback or validation_failed:
                states.add("fallback")
            elif (
                _boolean_field(observation, "success") is not False
                and (route_status == "worker" or legacy_metrics)
            ):
                if _boolean_field(observation, "cache_hit") is True:
                    states.add("cached")
                else:
                    states.add("generated")
    for states in requests.values():
        if "cached" in states:
            states.discard("generated")
    counts = {
        "recommendation_count": sum("recommended" in states for states in requests.values()),
        "attempted_count": sum("attempted" in states for states in requests.values()),
        "successful_generated_count": sum("generated" in states for states in requests.values()),
        "cached_count": sum("cached" in states for states in requests.values()),
        "fallback_count": sum("fallback" in states for states in requests.values()),
        "validation_failure_count": sum("validation_failed" in states for states in requests.values()),
        "staged_count": sum("staged" in states for states in requests.values()),
        "previewed_count": sum("previewed" in states for states in requests.values()),
        "approved_count": sum("approved" in states for states in requests.values()),
        "applied_count": sum("applied" in states for states in requests.values()),
        "rejected_count": sum("rejected" in states for states in requests.values()),
    }
    if counts["applied_count"]:
        status = "applied"
        reason = "staged writer artifacts reviewed, approved, and applied to workspace"
    elif counts["successful_generated_count"]:
        status = "successful_generated"
        reason = "validated candidate generation observed; parent review/application not implied"
    elif counts["staged_count"]:
        status = "staged_pending_review"
        reason = "writer candidates staged off-checkout; awaiting preview and approval"
    elif counts["cached_count"]:
        status = "cached"
        reason = "cached candidates reused; no new generation implied"
    elif counts["attempted_count"]:
        status = "attempted_or_fallback"
        reason = "invocation observed without successful generated candidates"
    elif counts["recommendation_count"]:
        status = "recommended_only"
        reason = "recommended only; no execution observed"
    else:
        status = "not_used"
        reason = "not used in this window; no writer execution observed"
    return {"status": status, "reason": reason, **counts}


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


def _parse_relative_or_iso(value: str) -> dt.datetime | None:
    normalized = value.strip().lower()
    now = dt.datetime.now(dt.timezone.utc)
    if len(normalized) > 1 and normalized[:-1].isdigit():
        amount = int(normalized[:-1])
        if normalized[-1] == "h":
            return now - dt.timedelta(hours=amount)
        if normalized[-1] == "d":
            return now - dt.timedelta(days=amount)
    return _parse_timestamp(value)


def parse_since(value: str) -> dt.datetime:
    parsed = _parse_relative_or_iso(value)
    if parsed is None:
        raise argparse.ArgumentTypeError(
            "--since must be an ISO-8601 timestamp or a duration such as 24h or 7d."
        )
    return parsed


def parse_until(value: str) -> dt.datetime:
    parsed = _parse_relative_or_iso(value)
    if parsed is None:
        raise argparse.ArgumentTypeError(
            "--until must be an ISO-8601 timestamp or a duration such as 24h or 7d."
        )
    return parsed


def filter_events(
    events: list[dict[str, Any]],
    *,
    profile: str | None = None,
    since: dt.datetime | None = None,
    until: dt.datetime | None = None,
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []
    for event in events:
        event_profile = str(
            _first_present(event, "profile", "operation", "route") or ""
        )
        if profile and event_profile != profile:
            continue
        if since is not None or until is not None:
            timestamp = _parse_timestamp(event.get("timestamp"))
            if since is not None and (timestamp is None or timestamp < since):
                continue
            if until is not None and timestamp is not None and timestamp > until:
                continue
        filtered.append(event)
    return filtered


def normalize_token_record(
    event: dict[str, Any],
    *,
    parent_model_override: str | None = None,
    parent_model_default: str | None = None,
) -> TokenRecord | None:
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

    parent_model_value = _first_present(
        event, "parent_model", "primary_model", "primary_model_name"
    )

    def token_field(*keys: str) -> float:
        return _first_number(event, *keys) or 0

    parent_model = (
        str(parent_model_value).strip()
        if parent_model_value is not None and str(parent_model_value).strip()
        else None
    )
    parent_model_measured = bool(parent_model) or bool(parent_model_override)
    if parent_model_override:
        parent_model = parent_model_override
    elif parent_model is None:
        parent_model = parent_model_default

    profile = str(_first_present(event, "profile", "operation", "route") or "unknown")
    raw_operation = str(event.get("operation") or "")
    operation = raw_operation if raw_operation and raw_operation != profile else "unknown"

    return TokenRecord(
        profile=profile,
        model=str(event.get("model") or "unknown"),
        cache_hit=cache_hit,
        source_tokens=source,
        worker_input_tokens=worker_input,
        worker_output_tokens=worker_output,
        returned_summary_tokens=returned,
        parent_model=parent_model,
        operation=operation,
        worker_cache_read_tokens=token_field(
            "worker_cache_read_tokens", "cache_read_tokens"
        ),
        worker_cache_write_tokens=token_field(
            "worker_cache_write_tokens", "cache_write_tokens"
        ),
        parent_cache_read_tokens=token_field("parent_cache_read_tokens"),
        parent_cache_write_tokens=token_field("parent_cache_write_tokens"),
        parent_model_measured=parent_model_measured,
        direct_input_tokens=_first_number(event, "direct_input_tokens"),
        direct_output_tokens=_first_number(event, "direct_output_tokens"),
        parent_review_input_tokens=_first_number(event, "parent_review_input_tokens"),
        parent_application_output_tokens=_first_number(
            event, "parent_application_output_tokens"
        ),
        comparison_basis=event.get("comparison_basis"),
    )


def _diagnose_missing_fields(events: list[dict[str, Any]]) -> dict[str, int]:
    missing: dict[str, int] = {
        "missing_source_tokens": 0,
        "missing_worker_input_tokens": 0,
        "missing_returned_summary_tokens": 0,
    }
    for event in events:
        if _is_writer_event(event) and event.get("event_type") in {
            "profile_recommendation", "route_attempt", "route_result"
        } and _first_number(event, "estimated_source_tokens", "source_tokens") is None:
            continue
        source = _first_number(event, "estimated_source_tokens", "source_tokens")
        if source is None:
            missing["missing_source_tokens"] += 1
            continue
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
            missing["missing_worker_input_tokens"] += 1
            continue
        returned = _first_number(
            event, "returned_summary_tokens", "summary_tokens", "primary_output_tokens"
        )
        if returned is None:
            primary_saved = _first_number(event, "estimated_primary_tokens_saved")
            if primary_saved is not None:
                returned = max(source - primary_saved, 0)
        if returned is None:
            missing["missing_returned_summary_tokens"] += 1
    return missing


def _priced_input_tokens(
    tokens: float,
    cache_read_tokens: float,
    cache_write_tokens: float,
    pricing: ModelPricing,
) -> float:
    cache_read = min(max(cache_read_tokens, 0), tokens)
    cache_write = min(max(cache_write_tokens, 0), tokens - cache_read)
    regular = tokens - cache_read - cache_write
    return (
        regular * pricing.input
        + cache_read * pricing.cache_read
        + cache_write * pricing.cache_write
    ) / 1_000_000


def _credit_record(
    record: TokenRecord,
    pricing: PricingCatalog,
) -> dict[str, float | str | None] | None:
    if record.is_generation and not record.has_generation_comparison:
        return None
    worker_rates = pricing.get(record.model)
    parent_rates = pricing.get(record.parent_model)
    if worker_rates is None or parent_rates is None:
        return None

    if record.is_generation:
        direct = (
            record.direct_input_tokens * parent_rates.input
            + record.direct_output_tokens * parent_rates.output
        ) / 1_000_000
        routed = (
            record.worker_input_tokens * worker_rates.input
            + record.worker_output_tokens * worker_rates.output
            + record.parent_review_input_tokens * parent_rates.input
            + record.parent_application_output_tokens * parent_rates.output
        ) / 1_000_000
        return {
            "worker_model": record.model,
            "parent_model": record.parent_model,
            "direct_credits": direct,
            "routed_credits": routed,
            "credits_saved": direct - routed,
            "savings_percent": (direct - routed) / direct * 100 if direct else None,
        }

    direct = (
        _priced_input_tokens(
            record.source_tokens,
            record.parent_cache_read_tokens,
            record.parent_cache_write_tokens,
            parent_rates,
        )
        + record.returned_summary_tokens * parent_rates.output / 1_000_000
    )
    routed = (
        _priced_input_tokens(
            record.worker_input_tokens,
            record.worker_cache_read_tokens,
            record.worker_cache_write_tokens,
            worker_rates,
        )
        + record.worker_output_tokens * worker_rates.output / 1_000_000
        + record.returned_summary_tokens * parent_rates.output / 1_000_000
    )
    return {
        "worker_model": record.model,
        "parent_model": record.parent_model,
        "direct_credits": direct,
        "routed_credits": routed,
        "credits_saved": direct - routed,
        "savings_percent": (direct - routed) / direct * 100 if direct else None,
    }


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
    compression_records = [record for record in records if not record.is_generation]
    compression_source = sum(record.source_tokens for record in compression_records)
    primary_avoided = sum(record.primary_context_avoided for record in compression_records)
    end_to_end = worker_input + worker_output + returned
    net_saved = sum(record.net_tokens_saved for record in compression_records)
    return {
        "records": len(records),
        "source_tokens": source,
        "worker_input_tokens": worker_input,
        "worker_output_tokens": worker_output,
        "returned_summary_tokens": returned,
        "primary_context_avoided": primary_avoided if compression_records else None,
        "primary_reduction_percent": (
            primary_avoided / compression_source * 100 if compression_source else None
        ),
        "worker_processing_tokens": worker_input + worker_output,
        "end_to_end_routed_tokens": end_to_end,
        "net_tokens_saved": net_saved if compression_records else None,
        "net_savings_percent": (
            net_saved / compression_source * 100 if compression_source else None
        ),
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


def _bucket_key(timestamp: dt.datetime, group_by: str) -> str:
    if group_by == "day":
        return timestamp.strftime("%Y-%m-%d")
    if group_by == "week":
        monday = timestamp - dt.timedelta(days=timestamp.weekday())
        return monday.strftime("%Y-%m-%d")
    if group_by == "month":
        return timestamp.strftime("%Y-%m")
    return timestamp.strftime("%Y-%m-%d")


def _build_trend(
    events: list[dict[str, Any]],
    group_by: str,
    *,
    source_file: Path,
    pricing: PricingCatalog | None = None,
    parent_model: str | None = None,
) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unbucketed: list[dict[str, Any]] = []
    for event in events:
        ts = _parse_timestamp(event.get("timestamp"))
        if ts is None:
            unbucketed.append(event)
        else:
            buckets[_bucket_key(ts, group_by)].append(event)

    trend = []
    for period_start in sorted(buckets):
        bucket_events = buckets[period_start]
        bucket_read = ReadResult(bucket_events, len(bucket_events), 0)
        bucket_report = _build_core_report(
            bucket_events,
            source_file=source_file,
            read_result=bucket_read,
            pricing=pricing,
            parent_model=parent_model,
        )
        trend.append({"period_start": period_start, "group_by": group_by, **bucket_report})
    return trend


def _build_core_report(
    events: list[dict[str, Any]],
    *,
    source_file: Path,
    read_result: ReadResult,
    pricing: PricingCatalog | None = None,
    parent_model: str | None = None,
) -> dict[str, Any]:
    records = [
        record
        for event in events
        if (record := normalize_token_record(
            event,
            parent_model_override=parent_model,
            parent_model_default=pricing.baseline_model if pricing else None,
        )) is not None
    ]
    writer_usage = _writer_usage(events)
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
    cached_records = [
        record for record in records
        if record.cache_hit is True and not record.is_generation
    ]
    for record in records:
        if record.cache_hit is False and not record.is_generation:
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

    credit_records = [
        (record, _credit_record(record, pricing))
        for record in records
    ] if pricing is not None else []
    priced_records = [item for _, item in credit_records if item is not None]
    missing_comparison = sum(
        record.is_generation and not record.has_generation_comparison
        for record in records
    )
    missing_pricing = sum(
        (not record.is_generation or record.has_generation_comparison)
        and (
            pricing is None
            or pricing.get(record.model) is None
            or pricing.get(record.parent_model) is None
        )
        for record in records
    )
    unpriced_models: set[str] = set()
    if pricing is not None:
        for record, priced in credit_records:
            if priced is not None or (
                record.is_generation and not record.has_generation_comparison
            ):
                continue
            if pricing.get(record.model) is None:
                unpriced_models.add(record.model or "unknown worker model")
            if pricing.get(record.parent_model) is None:
                unpriced_models.add(record.parent_model or "unknown parent model")
    direct_credits = sum(float(item["direct_credits"]) for item in priced_records)
    routed_credits = sum(float(item["routed_credits"]) for item in priced_records)
    credits_saved = direct_credits - routed_credits
    credits_report = {
        "records": len(priced_records),
        "direct_credits": direct_credits if priced_records else None,
        "routed_credits": routed_credits if priced_records else None,
        "credits_saved": credits_saved if priced_records else None,
        "savings_percent": (
            credits_saved / direct_credits * 100
            if priced_records and direct_credits
            else None
        ),
        "records_missing_model_pricing": missing_pricing,
        "records_missing_generation_comparison": missing_comparison,
        "unpriced_models": sorted(unpriced_models),
        "unit": pricing.unit if pricing is not None else None,
    }

    by_profile_credits: dict[str, dict[str, Any]] = {}
    for profile in sorted({record.profile for record in records} | {"bulk-writer"}):
        token_records = [record for record in records if record.profile == profile]
        profile_records = [
            (record, priced)
            for record, priced in credit_records
            if record.profile == profile
        ]
        profile_priced = [priced for _, priced in profile_records if priced is not None]
        profile_direct = sum(float(item["direct_credits"]) for item in profile_priced)
        profile_routed = sum(float(item["routed_credits"]) for item in profile_priced)
        profile_saved = profile_direct - profile_routed
        profile_tokens = sum(
            record.worker_processing_tokens
            for record in token_records
        )
        profile_missing_comparison = sum(
            record.is_generation and not record.has_generation_comparison
            for record in token_records
        )
        by_profile_credits[profile] = {
            "records": len(token_records),
            "source_tokens": sum(record.source_tokens for record in token_records),
            "worker_processing_tokens": profile_tokens,
            "direct_credits": profile_direct if profile_priced else None,
            "routed_credits": profile_routed if profile_priced else None,
            "credits_saved": profile_saved if profile_priced else None,
            "savings_percent": (
                profile_saved / profile_direct * 100
                if profile_priced and profile_direct
                else None
            ),
            "records_missing_generation_comparison": profile_missing_comparison,
            "unavailable_reason": (
                "matched generation baseline and parent review/application tokens are required"
                if profile_missing_comparison
                else "complete token measurements are required"
                if not token_records and profile == "bulk-writer" and writer_usage["attempted_count"]
                else "not used in this window"
                if not token_records
                else "model pricing is required"
                if not profile_priced
                else None
            ),
        }

    compression_records = [record for record in records if not record.is_generation]
    avg_source = (
        sum(r.source_tokens for r in compression_records) / len(compression_records)
        if compression_records else 0.0
    )
    reader_fallback_count, _ = _count_boolean(
        [event for event in events if not _is_writer_event(event)],
        "fallback_used", "used_fallback", "fallback",
        true_values={"fallback", "fallback_used", "used_fallback"},
        false_values={"primary", "primary_only", "miss", "missed"},
    )
    effective_parent = parent_model or (pricing.baseline_model if pricing else None)
    parent_rates = pricing.get(effective_parent) if pricing else None
    estimated_fallback_cost = (
        reader_fallback_count * avg_source * parent_rates.input / 1_000_000
        if parent_rates and reader_fallback_count and avg_source
        else None
    )

    cache_credits_saved: float | None = None
    if pricing is not None and cache_estimates and cached_records:
        worker_rates_list = [
            r for r in (pricing.get(rec.model) for rec in cached_records) if r is not None
        ]
        if worker_rates_list:
            avg_input_rate = sum(r.input for r in worker_rates_list) / len(worker_rates_list)
            cache_credits_saved = sum(cache_estimates) * avg_input_rate / 1_000_000

    missing_fields = _diagnose_missing_fields(events)
    missing_total = sum(missing_fields.values())

    return {
        "source_file": str(source_file),
        "event_count": len(events),
        "operations": {
            "success_count": success_count,
            "success_samples": success_samples,
            "fallback_count": fallback_count,
            "fallback_samples": fallback_samples,
            "estimated_fallback_cost": estimated_fallback_cost,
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
        "writer_usage": writer_usage,
        "credits": credits_report,
        "credits_by_profile": by_profile_credits,
        "pricing": {
            "source_file": str(pricing.source_file) if pricing else None,
            "unit": pricing.unit if pricing else None,
            "models": sorted(pricing.models) if pricing else [],
            "baseline_model": pricing.baseline_model if pricing else None,
            "baseline_source": (
                "command_line"
                if parent_model
                else "pricing_configuration"
                if pricing and pricing.baseline_model
                else None
            ),
            "measured_records": sum(1 for r in records if r.parent_model_measured),
            "assumed_records": sum(1 for r in records if not r.parent_model_measured),
        },
        "cache": {
            "token_records": len(cached_records),
            "estimated_records": len(cache_estimates),
            "estimated_worker_tokens_avoided": cache_worker_tokens_avoided,
            "cache_credits_saved": cache_credits_saved,
            "basis": (
                "cache hits multiplied by average observed non-cached worker processing"
                if cache_worker_tokens_avoided is not None
                else "N/A: comparable cached and non-cached token records are required"
            ),
        },
        "by_profile": _group_token_records(records, "profile"),
        "by_model": _group_token_records(records, "model"),
        "by_operation": _group_token_records(records, "operation"),
        "data_quality": {
            "input_lines": read_result.non_empty_lines,
            "parsed_events": len(read_result.events),
            "malformed_lines": read_result.malformed_lines,
            "filtered_events": len(events),
            "token_records": len(records),
            "events_missing_complete_token_data": missing_total,
            **missing_fields,
        },
        "estimation": {
            "characters_per_token": 4,
            "is_exact_billing_or_quota": False,
            "context_compression_scope": "reader and legacy records only; generation excluded",
            "generation_comparison": (
                "matched_generation plus direct input/output and parent review/application "
                "tokens required; candidate transfer alone is not review/application evidence"
            ),
        },
    }


def build_report(
    events: list[dict[str, Any]],
    *,
    source_file: Path,
    read_result: ReadResult,
    pricing: PricingCatalog | None = None,
    parent_model: str | None = None,
    until: dt.datetime | None = None,
    group_by: str | None = None,
) -> dict[str, Any]:
    report = _build_core_report(
        events,
        source_file=source_file,
        read_result=read_result,
        pricing=pricing,
        parent_model=parent_model,
    )
    if group_by is not None:
        report["trend"] = _build_trend(
            events,
            group_by,
            source_file=source_file,
            pricing=pricing,
            parent_model=parent_model,
        )
    return report


def _format_tokens(value: object, *, signed: bool = False) -> str:
    number = _number_value(value)
    if number is None:
        return "N/A"
    rounded = int(round(number))
    return f"{rounded:+,}" if signed else f"{rounded:,}"


def _format_percent(value: object) -> str:
    number = _number_value(value)
    return "N/A" if number is None else f"{number:.2f}%"


def _format_credits(value: object, *, signed: bool = False) -> str:
    number = _number_value(value)
    if number is None:
        return "N/A"
    return f"{number:+,.4f}" if signed else f"{number:,.4f}"


def _format_rate(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return "N/A"
    return f"{numerator / denominator * 100:.1f}%"


def print_human_report(report: dict[str, Any]) -> None:
    print("Auto Router Credit Savings")
    print("=============================")
    print(f"Metrics: {report['source_file']}")
    baseline_model = report["pricing"].get("baseline_model")
    baseline_source = report["pricing"].get("baseline_source")
    if baseline_model:
        print(f"Direct baseline: {baseline_model} ({baseline_source})")
    measured = report["pricing"].get("measured_records", 0)
    assumed = report["pricing"].get("assumed_records", 0)
    if measured or assumed:
        print(f"Parent model: {measured} record(s) measured, {assumed} assumed.")
        if assumed:
            print(
                "Assumed records use the baseline model; set AUTO_ROUTER_PARENT_MODEL "
                "to improve accuracy."
            )
    print()
    print("Profile        Records   Tokens processed   Direct credits   Routed credits   Saved credits   Saved %")
    print("------------------------------------------------------------------------------------------------------")
    for profile in sorted(report["credits_by_profile"].keys()):
        totals = report["credits_by_profile"].get(profile)
        if totals is None:
            continue
        print(
            f"{profile:<14}"
            f"{totals['records']:>7}   "
            f"{_format_tokens(totals['worker_processing_tokens']):>16}   "
            f"{_format_credits(totals['direct_credits']):>15}   "
            f"{_format_credits(totals['routed_credits']):>14}   "
            f"{_format_credits(totals['credits_saved'], signed=True):>13}   "
            f"{_format_percent(totals['savings_percent']):>7}"
        )

    cache = report.get("cache", {})
    cache_saved = cache.get("cache_credits_saved")
    cache_avoided = cache.get("estimated_worker_tokens_avoided")
    if cache_avoided is not None:
        print(
            f"{'(cache hits)':<14}"
            f"{cache.get('token_records', 0):>7}   "
            f"{_format_tokens(cache_avoided):>16}   "
            f"{'':>15}   "
            f"{'':>14}   "
            f"{_format_credits(cache_saved, signed=True) if cache_saved is not None else 'N/A':>13}   "
            f"{'':>7}"
        )

    print()
    print(
        f"Total credits saved: {_format_credits(report['credits']['credits_saved'], signed=True)} "
        f"({_format_percent(report['credits']['savings_percent'])})"
    )
    writer_usage = report["writer_usage"]
    print(f"Bulk-writer usage: {writer_usage['status']} — {writer_usage['reason']}.")
    missing_comparison = report["credits"].get("records_missing_generation_comparison", 0)
    if missing_comparison:
        print(
            f"Writer savings: N/A for {missing_comparison} record(s): matched generation "
            "baseline and parent review/application tokens are required "
            "(comparison_basis=matched_generation)."
        )
    tokens = report.get("tokens", {})
    net_tokens_saved = tokens.get("net_tokens_saved")
    if net_tokens_saved is not None:
        cache_record_count = cache.get("token_records", 0)
        cache_record_label = "record" if cache_record_count == 1 else "records"
        print(
            f"Net tokens saved vs direct: {_format_tokens(net_tokens_saved, signed=True)} "
            f"({_format_percent(tokens.get('net_savings_percent'))}); includes "
            f"{cache_record_count} cache-hit {cache_record_label}."
        )
    missing_pricing = report["credits"].get("records_missing_model_pricing", 0)
    if missing_pricing:
        unpriced = ", ".join(report["credits"].get("unpriced_models") or []) or "unknown"
        print(
            f"Excluded from credits: {missing_pricing} record(s) with unpriced "
            f"model(s) ({unpriced}). Add a verified rate or pricing alias to "
            "config/model_pricing.yaml; otherwise these records remain excluded "
            "from credit estimates."
        )
    print(
        "Tokens processed means worker input plus worker output. Cache-hit records "
        "are included in net token savings; estimated worker tokens avoided by "
        "cache are shown separately and are not added again. Direct credits "
        "estimate the cost if the parent model handled the original input. "
        "Context avoidance and net token savings exclude generation records; "
        "writer credit comparisons require matched generation evidence."
    )

    ops = report.get("operations", {})
    success_count = ops.get("success_count", 0)
    success_samples = ops.get("success_samples", 0)
    fallback_count = ops.get("fallback_count", 0)
    fallback_samples = ops.get("fallback_samples", 0)
    validation_failures = ops.get("validation_failure_count", 0)
    validation_samples = ops.get("validation_samples", 0)
    retry_total = ops.get("retry_total", 0)
    avg_latency = ops.get("average_duration_ms")
    estimated_fallback_cost = ops.get("estimated_fallback_cost")

    if success_samples or fallback_samples or validation_samples or avg_latency:
        print()
        print("Operational Health")
        print("------------------")
        if success_samples:
            print(f"  Success rate:    {_format_rate(success_count, success_samples)} ({success_count}/{success_samples})")
        if fallback_samples:
            fallback_line = f"  Fallback rate:   {_format_rate(fallback_count, fallback_samples)} ({fallback_count}/{fallback_samples})"
            if estimated_fallback_cost is not None:
                fallback_line += f"  [est. {_format_credits(estimated_fallback_cost)} credits unrouted]"
            print(fallback_line)
        if validation_samples:
            print(f"  Validation failures: {_format_rate(validation_failures, validation_samples)} ({validation_failures}/{validation_samples})")
        if retry_total:
            print(f"  Total retries:   {retry_total}")
        if avg_latency is not None:
            print(f"  Avg latency:     {avg_latency:.0f} ms ({ops.get('duration_samples', 0)} samples)")

    dq = report.get("data_quality", {})
    missing_total = dq.get("events_missing_complete_token_data", 0)
    if missing_total:
        print()
        print("Data Quality Warnings")
        print("---------------------")
        print(f"  {missing_total} event(s) excluded from token accounting:")
        for field_name in ("missing_source_tokens", "missing_worker_input_tokens", "missing_returned_summary_tokens"):
            count = dq.get(field_name, 0)
            if count:
                label = field_name.replace("missing_", "").replace("_", " ")
                print(f"    {label}: {count}")

    if "trend" in report:
        print()
        print(f"Trend ({report['trend'][0]['group_by'] if report['trend'] else 'N/A'})")
        print("-" * 60)
        print(f"{'Period':<12}  {'Records':>7}  {'Saved credits':>13}  {'Saved %':>7}")
        for bucket in report["trend"]:
            period = bucket.get("period_start", "?")
            c = bucket.get("credits", {})
            print(
                f"{period:<12}  "
                f"{c.get('records', 0):>7}  "
                f"{_format_credits(c.get('credits_saved'), signed=True):>13}  "
                f"{_format_percent(c.get('savings_percent')):>7}"
            )


def build_parser_for_report() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auto-router report",
        description="Report Auto Router credit costs and token diagnostics.",
    )
    parser.add_argument(
        "--metrics-file",
        type=Path,
        default=metrics_path(),
        help="Path to metrics.jsonl (default: ~/.auto-router/metrics.jsonl).",
    )
    parser.add_argument(
        "--telemetry-file",
        type=Path,
        default=None,
        help=(
            "Path to telemetry.jsonl to merge by request_id. With default metrics, "
            "writer lifecycle events from default telemetry are included automatically."
        ),
    )
    parser.add_argument(
        "--pricing-file",
        type=Path,
        default=DEFAULT_PRICING_FILE,
        help="YAML model pricing file (credits per million tokens).",
    )
    parser.add_argument(
        "--parent-model",
        default=env_value("AUTO_ROUTER_PARENT_MODEL"),
        help="Model the user would have used directly, e.g. claude-opus-4.8.",
    )
    parser.add_argument("--profile", help="Include only one profile/operation/route.")
    parser.add_argument(
        "--since",
        type=parse_since,
        help="Include events since an ISO-8601 timestamp or duration such as 24h or 7d.",
    )
    parser.add_argument(
        "--until",
        type=parse_until,
        help="Include events up to an ISO-8601 timestamp or duration such as 7d.",
    )
    parser.add_argument(
        "--group-by",
        choices=["day", "week", "month"],
        default=None,
        help="Produce a time-series trend bucketed by day, week, or month.",
    )
    parser.add_argument(
        "--output-file",
        type=Path,
        default=None,
        help="Write output to a file instead of stdout.",
    )
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    return parser


def build_report_from_files(
    *,
    metrics_file: Path | None = None,
    telemetry_file: Path | None = None,
    pricing_file: Path = DEFAULT_PRICING_FILE,
    parent_model: str | None = None,
    profile: str | None = None,
    since: dt.datetime | None = None,
    until: dt.datetime | None = None,
    group_by: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    configured_metrics_file = metrics_file or metrics_path()
    events_file = configured_metrics_file
    if not events_file.exists():
        fallback_telemetry_file = telemetry_file or default_telemetry_path()
        if fallback_telemetry_file.exists():
            events_file = fallback_telemetry_file

    read_result = read_events_with_stats(events_file)

    all_events = read_result.events
    writer_only_telemetry = False
    if telemetry_file is None and configured_metrics_file == metrics_path():
        telemetry_file = default_telemetry_path()
        writer_only_telemetry = True
    if (
        telemetry_file is not None
        and telemetry_file.exists()
        and telemetry_file.resolve() != events_file.resolve()
    ):
        telemetry_result = read_events_with_stats(telemetry_file)
        telemetry_events = telemetry_result.events
        if writer_only_telemetry:
            telemetry_events = [
                event for event in telemetry_events if _is_writer_event(event)
            ]
        all_events = merge_events(all_events, telemetry_events)
        combined_non_empty = read_result.non_empty_lines + telemetry_result.non_empty_lines
        combined_malformed = read_result.malformed_lines + telemetry_result.malformed_lines
        read_result = ReadResult(all_events, combined_non_empty, combined_malformed)

    events = filter_events(
        all_events,
        profile=profile,
        since=since,
        until=until,
    )

    warnings: list[str] = []
    try:
        pricing = load_pricing(pricing_file)
    except ValueError as exc:
        warnings.append(str(exc))
        pricing = None

    report = build_report(
        events,
        source_file=events_file,
        read_result=read_result,
        pricing=pricing,
        parent_model=parent_model,
        until=until,
        group_by=group_by,
    )
    return report, warnings


def run_report(argv: Sequence[str] | None = None) -> int:
    parser = build_parser_for_report()
    args = parser.parse_args(list(argv) if argv is not None else sys.argv[1:])
    report, warnings = build_report_from_files(
        metrics_file=args.metrics_file,
        telemetry_file=args.telemetry_file,
        pricing_file=args.pricing_file,
        parent_model=args.parent_model,
        profile=args.profile,
        since=args.since,
        until=args.until,
        group_by=args.group_by,
    )
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)

    if args.json:
        output = json.dumps(report, indent=2, sort_keys=True)
    else:
        import io
        buf = io.StringIO()
        _stdout = sys.stdout
        sys.stdout = buf
        try:
            print_human_report(report)
        finally:
            sys.stdout = _stdout
        output = buf.getvalue()

    if args.output_file:
        args.output_file.parent.mkdir(parents=True, exist_ok=True)
        args.output_file.write_text(output, encoding="utf-8")
    else:
        print(output, end="")

    return 0


__all__ = [
    "ReadResult",
    "TokenRecord",
    "ModelPricing",
    "PricingCatalog",
    "load_pricing",
    "metrics_path",
    "read_events",
    "read_events_with_stats",
    "merge_events",
    "filter_events",
    "normalize_token_record",
    "build_report",
    "build_report_from_files",
    "print_human_report",
    "build_parser_for_report",
    "run_report",
    "parse_since",
    "parse_until",
]
