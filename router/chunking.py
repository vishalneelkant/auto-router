"""Line-aware, self-describing chunk planning for oversized worker corpora.

Sizes are measured as command-line cost: every worker prompt travels as one
process argument inside a JSON string, so quotes and backslashes expand when
the argument is escaped.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from typing import Sequence

MAX_CHUNKS = 64
MIN_BUDGET = 400
PREFERRED_CUT_FLOOR = 0.5
NEW_FILE_MIN_ROOM = 0.1
TRUNCATION_MARKER = " ...[line truncated]"
_BOUNDARY = re.compile(
    r"^ {0,4}(?:async def |def |class |func |fn |function |export |public |"
    r"private |protected |interface |type |struct |impl |module |resource |@|#{1,3} )"
)


class ChunkingError(ValueError):
    """Raised when a corpus cannot be split into valid chunks."""


@dataclass(frozen=True, slots=True)
class SourceFile:
    path: str
    content: str


@dataclass(frozen=True, slots=True)
class Span:
    path: str
    start: int
    end: int
    total: int


@dataclass(frozen=True, slots=True)
class Chunk:
    index: int
    total: int
    body: str
    spans: tuple[Span, ...]


def command_length(argument: str) -> int:
    """Exact length of one argument on a Windows command line."""
    return len(subprocess.list2cmdline([argument]))


def command_cost(text: str) -> int:
    """Upper bound of the command-line length contributed by text inside JSON."""
    escaped = json.dumps(text, ensure_ascii=False)[1:-1]
    return len(escaped) + escaped.count('"') + escaped.count("\\")


def _segment_tag(path: str, start: int, end: int, total: int) -> str:
    return (
        f"<file path={json.dumps(path, ensure_ascii=False)} "
        f'lines="L{start}-L{end}" total_lines="{total}">'
    )


def _segment_overhead(path: str, total: int) -> int:
    tag = _segment_tag(path, total, total, total)
    return command_cost(tag) + command_cost("\n</file>") + command_cost("\n") + 2


def _is_boundary(lines: Sequence[str], index: int) -> bool:
    if _BOUNDARY.match(lines[index]):
        return True
    return (
        index > 0
        and not lines[index - 1].strip()
        and bool(lines[index])
        and lines[index][0] not in " \t"
    )


def _preferred_cut(lines: Sequence[str], start: int, end: int) -> int:
    floor = start + max(1, int((end - start) * PREFERRED_CUT_FLOOR))
    for candidate in range(end - 1, floor - 1, -1):
        if _is_boundary(lines, candidate):
            return candidate
    return end


def _numbered_cost(number: int, line: str) -> int:
    return command_cost(f"{number}|{line}") + command_cost("\n")


def _fit_line(number: int, line: str, limit: int) -> str:
    text = line
    while text:
        candidate = text + TRUNCATION_MARKER
        if _numbered_cost(number, candidate) <= limit:
            return candidate
        text = text[: int(len(text) * 0.8)]
    if _numbered_cost(number, TRUNCATION_MARKER.strip()) <= limit:
        return TRUNCATION_MARKER.strip()
    raise ChunkingError("Chunk budget is too small to hold a single source line.")


class _Packer:
    def __init__(self, budget: int) -> None:
        self.budget = budget
        self.used = 0
        self.segments: list[str] = []
        self.spans: list[Span] = []
        self.finished: list[tuple[str, tuple[Span, ...]]] = []

    def add(self, source: str, lines: Sequence[str], start: int, end: int, total: int, cost: int) -> None:
        numbered = "\n".join(
            f"{number}|{lines[number - 1]}" for number in range(start, end + 1)
        )
        tag = _segment_tag(source, start, end, total)
        self.segments.append(f"{tag}\n{numbered}\n</file>")
        self.spans.append(Span(source, start, end, total))
        self.used += cost

    def flush(self) -> None:
        if self.segments:
            self.finished.append(("\n".join(self.segments), tuple(self.spans)))
        self.segments = []
        self.spans = []
        self.used = 0


def plan_chunks(files: Sequence[SourceFile], *, budget: int) -> list[Chunk]:
    """Pack files into chunks whose body cost never exceeds the budget.

    Lines are never split. When a file must span chunks the cut prefers a
    declaration or paragraph boundary in the second half of the available room.
    Files that fit in one chunk are not split across chunks.
    """
    if budget < MIN_BUDGET:
        raise ChunkingError(
            "The command-line budget leaves too little room for source content."
        )

    packer = _Packer(budget)
    for source in files:
        lines = source.content.splitlines()
        total = len(lines)
        if not total:
            continue
        costs = [_numbered_cost(number, line) for number, line in enumerate(lines, 1)]
        overhead = _segment_overhead(source.path, total)
        whole_cost = sum(costs) + overhead
        position = 0
        while position < total:
            if (
                position == 0
                and packer.segments
                and packer.used + whole_cost > budget
                and whole_cost <= budget
            ):
                packer.flush()
            room = budget - packer.used - overhead
            if packer.segments and room < budget * NEW_FILE_MIN_ROOM:
                packer.flush()
                continue
            if costs[position] > room:
                if packer.segments:
                    packer.flush()
                    continue
                lines[position] = _fit_line(position + 1, lines[position], room)
                costs[position] = _numbered_cost(position + 1, lines[position])
                continue
            end = position
            spent = 0
            while end < total and spent + costs[end] <= room:
                spent += costs[end]
                end += 1
            if end < total:
                cut = _preferred_cut(lines, position, end)
                if cut < end:
                    spent = sum(costs[position:cut])
                    end = cut
            packer.add(source.path, lines, position + 1, end, total, spent + overhead)
            position = end
            if position < total:
                packer.flush()
    packer.flush()

    if not packer.finished:
        raise ChunkingError("There is no source content to split.")
    if len(packer.finished) > MAX_CHUNKS:
        raise ChunkingError(
            f"The corpus needs {len(packer.finished)} chunks; the limit is {MAX_CHUNKS}."
        )
    count = len(packer.finished)
    return [
        Chunk(index, count, body, spans)
        for index, (body, spans) in enumerate(packer.finished, start=1)
    ]


def split_text(text: str, budget: int) -> list[str]:
    """Split free text on line boundaries; over-long lines are split by size."""
    if budget < MIN_BUDGET:
        raise ChunkingError("The command-line budget leaves too little room for text.")
    pieces: list[str] = []
    current: list[str] = []
    used = 0
    for line in text.splitlines(keepends=True):
        while command_cost(line) > budget:
            size = max(1, int(len(line) * budget / command_cost(line)) - 1)
            line, rest = line[:size], line[size:]
            if current:
                pieces.append("".join(current))
                current, used = [], 0
            pieces.append(line)
            line = rest
        cost = command_cost(line)
        if used + cost > budget and current:
            pieces.append("".join(current))
            current, used = [], 0
        current.append(line)
        used += cost
    if current:
        pieces.append("".join(current))
    return pieces or [text]
