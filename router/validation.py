from __future__ import annotations

import json
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from .context import is_sensitive_path


SCHEMA_VERSION = 1


class OutputValidationError(ValueError):
    """Raised when a delegated worker returns an invalid result."""


def validate_candidate_targets(
    targets: list[str] | tuple[str, ...],
    *,
    repository_root: str | Path,
    max_files: int,
) -> tuple[str, ...]:
    if not targets or len(targets) > max_files:
        raise OutputValidationError(
            f"Candidate targets must contain between 1 and {max_files} files."
        )
    root = Path(repository_root).resolve()
    if not root.is_dir():
        raise OutputValidationError("Candidate repository must be an existing directory.")
    normalized: list[str] = []
    seen: set[str] = set()
    for target in targets:
        if not isinstance(target, str) or not target.strip():
            raise OutputValidationError("Candidate target must be non-empty text.")
        portable = target.replace("\\", "/")
        parts = portable.split("/")
        if (
            PureWindowsPath(target).drive
            or PurePosixPath(portable).is_absolute()
            or any(
                part in {"", ".", ".."}
                or part != part.rstrip(" .")
                or ":" in part
                or any(ord(char) < 32 for char in part)
                for part in parts
            )
        ):
            raise OutputValidationError("Candidate target must be a relative file path.")
        path = root.joinpath(*parts)
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError) as exc:
            raise OutputValidationError(f"Candidate target cannot be resolved: {exc}") from exc
        if (
            not resolved.is_relative_to(root)
            or any(part.casefold() in {".git", ".hg", ".svn"} for part in parts)
            or is_sensitive_path(Path(portable))
            or is_sensitive_path(resolved.relative_to(root))
            or any(
                part.casefold() in {".git", ".hg", ".svn"}
                for part in resolved.relative_to(root).parts
            )
            or path.is_dir()
        ):
            raise OutputValidationError("Candidate target is excluded or outside the repository.")
        key = resolved.relative_to(root).as_posix().casefold()
        if key in seen or any(
            key.startswith(previous + "/") or previous.startswith(key + "/")
            for previous in seen
        ):
            raise OutputValidationError("Candidate targets must be unique and non-overlapping.")
        seen.add(key)
        normalized.append(portable)
    return tuple(normalized)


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
    *,
    repository_root: str | Path | None = None,
    expected_targets: tuple[str, ...] = (),
    max_files: int = 3,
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
    if type(payload.get("schema_version")) is not int or payload["schema_version"] != SCHEMA_VERSION:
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

    if schema_name == "candidate_batch":
        _require_exact_keys(payload, {"schema_version", "kind", "artifacts"})
        if payload["kind"] != "candidate_batch":
            raise OutputValidationError("Worker output kind must be 'candidate_batch'.")
        artifacts = payload["artifacts"]
        if not isinstance(artifacts, list) or not artifacts:
            raise OutputValidationError("Candidate artifacts must be a non-empty list.")
        for artifact in artifacts:
            if not isinstance(artifact, dict):
                raise OutputValidationError("Each candidate artifact must be an object.")
            _require_exact_keys(artifact, {"target", "content"}, {"language"})
            if not isinstance(artifact["content"], str) or not artifact["content"].strip():
                raise OutputValidationError("Candidate content must be non-empty text.")
            if "language" in artifact and not isinstance(artifact["language"], str):
                raise OutputValidationError("Candidate language must be text.")
        if repository_root is None or not expected_targets:
            raise OutputValidationError("Candidate batches require a repository and requested targets.")
        actual = validate_candidate_targets(
            [artifact["target"] for artifact in artifacts],
            repository_root=repository_root,
            max_files=max_files,
        )
        expected = validate_candidate_targets(
            expected_targets, repository_root=repository_root, max_files=max_files
        )
        if set(actual) != set(expected):
            raise OutputValidationError("Candidate artifacts must match all requested targets.")
        return {
            **payload,
            "artifacts": [
                {**artifact, "target": target}
                for artifact, target in zip(artifacts, actual)
            ],
        }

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
