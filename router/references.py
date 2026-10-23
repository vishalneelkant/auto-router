"""Validate and normalize source citations returned by workers."""

from __future__ import annotations

import re
from typing import Iterable, Mapping, Sequence

_CITATION = re.compile(
    r"^\W*(?P<path>.+?):\s*L?(?P<start>\d+)(?:\s*[-\u2010-\u2015]\s*L?(?P<end>\d+))?\W*$"
)


def _canonical(path: str) -> str:
    return path.replace("\\", "/").strip().casefold()


def _resolve(path: str, files: Mapping[str, int]) -> str | None:
    if path in files:
        return path
    wanted = _canonical(path)
    canonical_files = {name: _canonical(name) for name in files}
    for name, canonical in canonical_files.items():
        if canonical == wanted:
            return name
    suffix_matches = [
        name
        for name, canonical in canonical_files.items()
        if canonical.endswith("/" + wanted) or wanted.endswith("/" + canonical)
    ]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    basename = wanted.rsplit("/", 1)[-1]
    basename_matches = [
        name for name, canonical in canonical_files.items()
        if canonical.rsplit("/", 1)[-1] == basename
    ]
    return basename_matches[0] if len(basename_matches) == 1 else None


def normalize_references(
    references: Iterable[str],
    files: Mapping[str, int],
    *,
    keep: Sequence[str] = (),
) -> list[str]:
    """Return sorted, merged ``path:Lstart-Lend`` citations for known files.

    Citations that cannot be parsed or resolved to a supplied file are dropped,
    except exact strings listed in ``keep`` (references the caller supplied).
    """
    ranges: dict[str, list[tuple[int, int]]] = {}
    kept: list[str] = []
    for reference in references:
        text = reference.strip()
        if text in keep:
            if text not in kept:
                kept.append(text)
            continue
        match = _CITATION.match(text)
        if match is None:
            continue
        name = _resolve(match.group("path"), files)
        if name is None:
            continue
        total = files[name]
        start = int(match.group("start"))
        end = int(match.group("end") or start)
        if start > end:
            start, end = end, start
        if total <= 0 or start > total:
            continue
        ranges.setdefault(name, []).append((max(start, 1), min(end, total)))

    order = {name: index for index, name in enumerate(files)}
    normalized: list[str] = []
    for name in sorted(ranges, key=lambda item: order[item]):
        merged: list[list[int]] = []
        for start, end in sorted(ranges[name]):
            if merged and start <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        normalized.extend(f"{name}:L{start}-L{end}" for start, end in merged)
    return normalized + kept
