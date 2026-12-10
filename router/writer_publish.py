"""Crash-safe, no-clobber file publication for staged Auto Router artifacts."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

from .context import is_sensitive_path
from .validation import OutputValidationError, validate_candidate_targets


class PublicationError(RuntimeError):
    """Raised when staged artifacts fail publication preconditions or disk writes."""

    def __init__(self, message: str, *, code: str = "publication_error") -> None:
        super().__init__(message)
        self.code = code


def compute_bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_no_symlink_ancestors(root: Path, portable_rel: str) -> Path:
    current = root
    for part in portable_rel.split("/")[:-1]:
        current = current / part
        if current.is_symlink():
            raise PublicationError(
                f"Parent directory cannot be a symlink: {current}",
                code="unsafe_target",
            )
    dest = root.joinpath(*portable_rel.split("/"))
    if dest.is_symlink():
        raise PublicationError(
            f"Target path cannot be a symlink: {portable_rel}",
            code="unsafe_target",
        )
    return dest


def inspect_base_state(
    repo_root: str | Path,
    targets: Sequence[str],
    *,
    max_files: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Inspect on-disk state for normalized targets without modifying files."""
    if not targets:
        raise PublicationError("At least one target is required.", code="unsafe_target")
    try:
        normalized = validate_candidate_targets(
            tuple(targets),
            repository_root=repo_root,
            max_files=max_files or len(targets),
        )
    except OutputValidationError as exc:
        raise PublicationError(str(exc), code="unsafe_target") from exc

    root = Path(repo_root).resolve()
    state: dict[str, dict[str, Any]] = {}
    for target in normalized:
        dest = _ensure_no_symlink_ancestors(root, target)
        if not os.path.lexists(dest):
            state[target] = {"exists": False, "base_sha256": None}
            continue
        if dest.is_symlink() or dest.is_dir() or not dest.is_file():
            raise PublicationError(
                f"Target path is not a regular writable file: {target}",
                code="unsafe_target",
            )
        state[target] = {
            "exists": True,
            "base_sha256": compute_file_sha256(dest),
        }
    return state


def base_fingerprint(base_state: Mapping[str, Mapping[str, Any]]) -> str:
    """Compute a deterministic digest of target existence and base file hashes."""
    digest = hashlib.sha256()
    for target in sorted(base_state):
        entry = base_state[target]
        exists_flag = "1" if entry.get("exists") else "0"
        base_hash = entry.get("base_sha256") or ""
        digest.update(f"{target}\0{exists_flag}\0{base_hash}\n".encode("utf-8"))
    return digest.hexdigest()


def _rollback_writes(
    created_paths: list[Path],
    backups: list[tuple[Path, bytes, int]],
) -> list[str]:
    errors: list[str] = []
    for path in reversed(created_paths):
        try:
            if path.exists():
                path.unlink()
        except OSError as exc:
            errors.append(f"unlink {path}: {exc}")
    for path, original_bytes, mode in reversed(backups):
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".auto-router-rb-", dir=str(path.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(original_bytes)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(tmp_path, mode)
                os.replace(tmp_path, path)
            except Exception:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise
        except OSError as exc:
            errors.append(f"restore {path}: {exc}")
    return errors


def _write_new_exclusive(dest: Path, raw_bytes: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(dest, flags, 0o644)
    except FileExistsError as exc:
        raise PublicationError(
            f"Target already exists on disk (no-clobber): {dest.name}",
            code="target_exists",
        ) from exc
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw_bytes)
        handle.flush()
        os.fsync(handle.fileno())


def _write_atomic_replace(dest: Path, raw_bytes: bytes) -> None:
    mode = os.stat(dest).st_mode & 0o777
    fd, tmp_name = tempfile.mkstemp(prefix=".auto-router-pub-", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def publish_artifacts(
    *,
    repo_root: str | Path,
    artifacts: Sequence[Mapping[str, Any]],
    expected_base_state: Mapping[str, Mapping[str, Any]],
    allow_existing: bool = False,
) -> list[dict[str, Any]]:
    """Verify containment/preconditions and atomically publish staged artifacts."""
    if not artifacts:
        raise PublicationError("No artifacts to publish.", code="unsafe_target")

    targets = [str(item["target"]) for item in artifacts]
    try:
        normalized_targets = validate_candidate_targets(
            targets,
            repository_root=repo_root,
            max_files=len(targets),
        )
    except OutputValidationError as exc:
        raise PublicationError(str(exc), code="unsafe_target") from exc

    root = Path(repo_root).resolve()
    current_state = inspect_base_state(root, normalized_targets, max_files=len(normalized_targets))

    prepared_writes: list[tuple[str, Path, bytes, bool, str]] = []
    for artifact, target in zip(artifacts, normalized_targets):
        dest = _ensure_no_symlink_ancestors(root, target)
        rel_resolved = dest.resolve(strict=False).relative_to(root)
        if is_sensitive_path(Path(target)) or is_sensitive_path(rel_resolved):
            raise PublicationError(f"Sensitive target rejected: {target}", code="unsafe_target")

        expected = expected_base_state.get(target)
        if expected is None:
            raise PublicationError(
                f"Target {target} was not included in prepared preconditions.",
                code="precondition_failed",
            )
        actual = current_state[target]
        if not allow_existing:
            if expected.get("exists") or actual["exists"]:
                raise PublicationError(
                    f"Target already exists (pass --allow-existing to update): {target}",
                    code="target_exists",
                )
        else:
            if bool(expected.get("exists")) != bool(actual["exists"]):
                raise PublicationError(
                    f"Target existence changed since preparation: {target}",
                    code="base_mismatch",
                )
            if actual["exists"] and expected.get("base_sha256") != actual["base_sha256"]:
                raise PublicationError(
                    f"Target modified on disk since preparation: {target}",
                    code="base_mismatch",
                )

        content = str(artifact["content"])
        raw_bytes = content.encode("utf-8")
        expected_hash = str(artifact.get("sha256") or compute_bytes_sha256(raw_bytes))
        actual_hash = compute_bytes_sha256(raw_bytes)
        if actual_hash != expected_hash:
            raise PublicationError(
                f"Staged artifact digest mismatch for {target}.",
                code="precondition_failed",
            )
        prepared_writes.append((target, dest, raw_bytes, bool(actual["exists"]), actual_hash))

    created_paths: list[Path] = []
    backups: list[tuple[Path, bytes, int]] = []
    published: list[dict[str, Any]] = []

    try:
        for target, dest, raw_bytes, existed, expected_hash in prepared_writes:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if existed:
                mode = os.stat(dest).st_mode & 0o777
                backups.append((dest, dest.read_bytes(), mode))
                _write_atomic_replace(dest, raw_bytes)
            else:
                _write_new_exclusive(dest, raw_bytes)
                created_paths.append(dest)

            written_hash = compute_file_sha256(dest)
            if written_hash != expected_hash:
                raise PublicationError(
                    f"Post-write digest verification failed for {target}.",
                    code="io_error",
                )
            published.append(
                {
                    "target": target,
                    "bytes": len(raw_bytes),
                    "dest_sha256": written_hash,
                    "existed": existed,
                }
            )
    except Exception as exc:
        rollback_errors = _rollback_writes(created_paths, backups)
        if rollback_errors:
            raise PublicationError(
                f"Publication failed ({exc}) and rollback encountered errors: {'; '.join(rollback_errors)}",
                code="rollback_failed",
            ) from exc
        if isinstance(exc, PublicationError):
            raise
        raise PublicationError(f"Publication failed: {exc}", code="io_error") from exc

    return published
