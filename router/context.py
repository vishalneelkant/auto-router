"""Deterministic routing context collection for Auto Router."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .contracts import RoutingContext


DEFAULT_CONTEXT_WINDOW_TOKENS = 8000
APPROXIMATE_CHARS_PER_TOKEN = 4

_REFERENCE_PATTERN = re.compile(r"(?:(?:#L\d+)|(?::\d+(?::\d+)?)|(?:\bline\b))", re.I)
_SENSITIVE_PATH_PATTERNS = (
    re.compile(r"(?:^|[\\/])\.env(?:\..+)?$", re.I),
    re.compile(r"(?:^|[\\/])(?:id_rsa|id_dsa|id_ecdsa|id_ed25519)$", re.I),
    re.compile(r"(?:^|[\\/]).*(?:secret|secrets|credential|credentials|private|privkey).*$", re.I),
    re.compile(r"(?:^|[\\/]).*\.(?:pem|key|p12|pfx|jks|keystore|asc|crt|cer|der)$", re.I),
    re.compile(r"(?:^|[\\/])(?:\.npmrc|\.netrc|pgpass)$", re.I),
)


@dataclass(frozen=True, slots=True)
class CollectedFileContext:
    """Per-file metrics gathered for routing."""

    path: str
    line_count: int
    total_bytes: int
    token_count: int
    content_hash: str | None
    contains_binary: bool
    contains_sensitive_paths: bool
    has_reference_pattern: bool


@dataclass(frozen=True, slots=True)
class CollectedContext:
    """Aggregated deterministic context plus file-level details."""

    routing_context: RoutingContext
    files: tuple[CollectedFileContext, ...]
    content_hashes: tuple[str | None, ...]
    aggregate_content_hash: str

    def to_routing_context(self) -> RoutingContext:
        return self.routing_context


@dataclass(frozen=True, slots=True)
class ContextCollector:
    """Collects routing context without leaking file contents."""

    default_context_window_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS

    def __post_init__(self) -> None:
        if self.default_context_window_tokens <= 0:
            raise ValueError("default_context_window_tokens must be positive.")

    def collect(
        self,
        paths: Sequence[str | Path] | str | Path,
        *,
        repository: str | None = None,
        cwd: str | Path | None = None,
        branch: str | None = None,
        references: Sequence[str] = (),
        independent_tasks: Sequence[object] | None = None,
        independent_task_count: int | None = None,
        context_usage_percent: float | None = None,
    ) -> CollectedContext:
        normalized_paths = _normalize_paths(paths)
        file_paths = _expand_paths(normalized_paths)
        repo_root = _repository_root(normalized_paths, cwd)
        files = [_collect_file_context(path, repo_root=repo_root) for path in file_paths]

        total_line_count = sum(file.line_count for file in files)
        total_bytes = sum(file.total_bytes for file in files)
        total_token_count = sum(file.token_count for file in files)
        content_hashes = tuple(file.content_hash for file in files)

        reference_count = len(tuple(references))
        has_reference_pattern = any(
            _REFERENCE_PATTERN.search(reference) is not None for reference in references
        )

        if independent_tasks is not None:
            computed_task_count = len(tuple(independent_tasks))
            if (
                independent_task_count is not None
                and independent_task_count != computed_task_count
            ):
                raise ValueError(
                    "independent_tasks and independent_task_count must match when both are provided."
                )
            task_count = computed_task_count
        else:
            task_count = independent_task_count or 0

        collected_branch, has_uncommitted_changes, has_untracked_files = _collect_git_state(
            repo_root
        )
        branch_name = branch if branch is not None else collected_branch

        explicit_context_usage = context_usage_percent is not None
        if context_usage_percent is None:
            context_usage_percent = round(
                total_token_count / self.default_context_window_tokens * 100,
                2,
            )

        routing_context = RoutingContext(
            repository=repository or repo_root.name,
            cwd=str(_resolve_base_cwd(cwd or repo_root)),
            branch=branch_name,
            file_count=len(files),
            line_count=total_line_count,
            token_count=total_token_count,
            total_bytes=total_bytes,
            estimated_context_tokens=total_token_count,
            context_usage_percent=context_usage_percent,
            independent_task_count=task_count,
            has_reference_pattern=has_reference_pattern,
            contains_binary=any(file.contains_binary for file in files),
            contains_sensitive_paths=any(
                file.contains_sensitive_paths for file in files
            ),
            explicit_context_usage=explicit_context_usage,
            reference_count=reference_count,
            has_uncommitted_changes=has_uncommitted_changes,
            has_untracked_files=has_untracked_files,
        )

        aggregate_content_hash = _aggregate_content_hash(files)
        return CollectedContext(
            routing_context=routing_context,
            files=tuple(files),
            content_hashes=content_hashes,
            aggregate_content_hash=aggregate_content_hash,
        )


def collect_context(
    paths: Sequence[str | Path] | str | Path,
    *,
    repository: str | None = None,
    cwd: str | Path | None = None,
    branch: str | None = None,
    references: Sequence[str] = (),
    independent_tasks: Sequence[object] | None = None,
    independent_task_count: int | None = None,
    context_usage_percent: float | None = None,
    default_context_window_tokens: int = DEFAULT_CONTEXT_WINDOW_TOKENS,
) -> CollectedContext:
    collector = ContextCollector(
        default_context_window_tokens=default_context_window_tokens
    )
    return collector.collect(
        paths,
        repository=repository,
        cwd=cwd,
        branch=branch,
        references=references,
        independent_tasks=independent_tasks,
        independent_task_count=independent_task_count,
        context_usage_percent=context_usage_percent,
    )


def _normalize_paths(paths: Sequence[str | Path] | str | Path) -> tuple[Path, ...]:
    if isinstance(paths, (str, Path)):
        path_items: Sequence[str | Path] = (paths,)
    else:
        path_items = paths

    normalized = []
    for path in path_items:
        normalized.append(Path(path).expanduser().resolve(strict=False))
    return tuple(normalized)


def _repository_root(paths: Sequence[Path], cwd: str | Path | None) -> Path:
    if cwd is not None:
        return Path(cwd).expanduser().resolve(strict=False)
    if paths:
        candidates = [path if path.is_dir() else path.parent for path in paths]
        try:
            common = Path(os.path.commonpath([str(candidate) for candidate in candidates]))
        except ValueError:
            common = candidates[0]
        return common.resolve(strict=False)
    return Path.cwd().resolve(strict=False)


def _resolve_base_cwd(cwd: str | Path) -> Path:
    return Path(cwd).expanduser().resolve(strict=False)


def _expand_paths(paths: Sequence[Path]) -> tuple[Path, ...]:
    files: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        if not path.exists():
            raise FileNotFoundError(path)
        candidates = [path]
        if path.is_dir():
            candidates = sorted(
                (child for child in path.rglob("*") if child.is_file()),
                key=lambda candidate: str(candidate).lower(),
            )
        for candidate in candidates:
            key = os.path.normcase(str(candidate.resolve(strict=False)))
            if key in seen:
                continue
            seen.add(key)
            files.append(candidate.resolve(strict=False))
    files.sort(key=lambda candidate: str(candidate).lower())
    return tuple(files)


def _collect_file_context(path: Path, *, repo_root: Path | None = None) -> CollectedFileContext:
    normalized_path = str(path)
    check_path = (
        path.relative_to(repo_root)
        if repo_root is not None and path.is_relative_to(repo_root)
        else path
    )
    is_sensitive = is_sensitive_path(check_path)
    if is_sensitive:
        return CollectedFileContext(
            path=normalized_path,
            line_count=0,
            total_bytes=0,
            token_count=0,
            content_hash=None,
            contains_binary=False,
            contains_sensitive_paths=True,
            has_reference_pattern=False,
        )

    raw = path.read_bytes()
    content_hash = hashlib.sha256(raw).hexdigest()
    contains_binary = _looks_binary(raw)
    if contains_binary:
        line_count = 0
        token_count = _approximate_tokens(len(raw))
    else:
        text = raw.decode("utf-8")
        line_count = len(text.splitlines()) if text else 0
        token_count = _approximate_tokens(len(text))

    return CollectedFileContext(
        path=normalized_path,
        line_count=line_count,
        total_bytes=len(raw),
        token_count=token_count,
        content_hash=content_hash,
        contains_binary=contains_binary,
        contains_sensitive_paths=False,
        has_reference_pattern=False,
    )


def _aggregate_content_hash(files: Sequence[CollectedFileContext]) -> str:
    digest = hashlib.sha256()
    for file in files:
        digest.update(file.path.encode("utf-8"))
        digest.update(b"\0")
        digest.update((file.content_hash or "<sensitive>").encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _approximate_tokens(size: int) -> int:
    return max(1, (size + APPROXIMATE_CHARS_PER_TOKEN - 1) // APPROXIMATE_CHARS_PER_TOKEN)


def is_sensitive_path(path: Path) -> bool:
    normalized = str(path).replace("\\", "/")
    # macOS symlinks /var and /tmp to /private/var and /private/tmp; strip that OS prefix
    # so temp/fixture paths are not misclassified by the `private` filename rule.
    if sys.platform == "darwin" and normalized.startswith(("/private/var/", "/private/tmp/")):
        normalized = "/" + normalized[len("/private/"):]
    return any(pattern.search(normalized) is not None for pattern in _SENSITIVE_PATH_PATTERNS)


def _looks_binary(raw: bytes) -> bool:
    if not raw:
        return False
    if b"\x00" in raw:
        return True
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _collect_git_state(root: Path) -> tuple[str | None, bool, bool]:
    try:
        branch_completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        status_completed = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain=v1"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None, False, False

    branch = branch_completed.stdout.strip() or None
    if branch == "HEAD":
        branch = None

    has_untracked_files = False
    has_uncommitted_changes = False
    for line in status_completed.stdout.splitlines():
        if line.startswith("??"):
            has_untracked_files = True
        elif line.strip():
            has_uncommitted_changes = True

    return branch, has_uncommitted_changes, has_untracked_files


__all__ = [
    "APPROXIMATE_CHARS_PER_TOKEN",
    "DEFAULT_CONTEXT_WINDOW_TOKENS",
    "CollectedContext",
    "CollectedFileContext",
    "ContextCollector",
    "collect_context",
]
