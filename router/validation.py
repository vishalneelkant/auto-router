from __future__ import annotations

import json
from typing import Any


SCHEMA_VERSION = 1


class OutputValidationError(ValueError):
    """Raised when a delegated worker returns an invalid result."""


def _require_exact_keys(
    payload: dict[str, Any],
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    optional = optional or set()
    missing = required - payload.keys()
    unknown = payload.keys() - required - optional
    if missing:
        raise OutputValidationError(
            f"Worker output is missing fields: {', '.join(sorted(missing))}"
        )
    if unknown:
        raise OutputValidationError(
            f"Worker output has unknown fields: {', '.join(sorted(unknown))}"
        )


def parse_worker_output(
    output: str,
    schema_name: str,
    max_chars: int,
) -> dict[str, Any]:
    if not output.strip():
        raise OutputValidationError("Worker output is empty.")
    if len(output) > max_chars:
        raise OutputValidationError(
            f"Worker output exceeds the {max_chars}-character limit."
        )

    try:
        payload = json.loads(output)
    except json.JSONDecodeError as exc:
        raise OutputValidationError(
            f"Worker output is not valid JSON: {exc.msg}"
        ) from exc

    if not isinstance(payload, dict):
        raise OutputValidationError("Worker output must be a JSON object.")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise OutputValidationError(
            f"Unsupported worker schema version: {payload.get('schema_version')!r}"
        )

    if schema_name == "summary":
        _require_exact_keys(
            payload,
            {"schema_version", "kind", "summary", "references"},
        )
        if payload["kind"] != "summary":
            raise OutputValidationError("Worker output kind must be 'summary'.")
        if not isinstance(payload["summary"], str) or not payload["summary"].strip():
            raise OutputValidationError("Worker summary must be non-empty text.")
        if not isinstance(payload["references"], list) or not all(
            isinstance(reference, str) for reference in payload["references"]
        ):
            raise OutputValidationError(
                "Worker summary references must be a list of strings."
            )
        return payload

    if schema_name == "candidate_code":
        _require_exact_keys(
            payload,
            {"schema_version", "kind", "content"},
            {"language", "target"},
        )
        if payload["kind"] != "candidate_code":
            raise OutputValidationError(
                "Worker output kind must be 'candidate_code'."
            )
        if not isinstance(payload["content"], str) or not payload["content"].strip():
            raise OutputValidationError("Candidate code must be non-empty text.")
        for optional_text in ("language", "target"):
            if optional_text in payload and not isinstance(
                payload[optional_text],
                str,
            ):
                raise OutputValidationError(
                    f"Candidate field '{optional_text}' must be text."
                )
        return payload

    raise OutputValidationError(f"Unknown output schema: {schema_name}")
