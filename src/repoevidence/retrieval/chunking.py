"""Deterministic line-window chunking shared by indexing and benchmarks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from repoevidence.parse.syntactic import Declaration

DEFAULT_WINDOW = 20
DEFAULT_STRIDE = 10
MAX_SYMBOL_CHUNK_LINES = 40


@dataclass(frozen=True)
class TextChunk:
    start_line: int
    end_line: int
    text: str


def chunk_lines(
    content: str, window: int = DEFAULT_WINDOW, stride: int = DEFAULT_STRIDE
) -> list[TextChunk]:
    lines = content.splitlines()
    chunks: list[TextChunk] = []
    for start in range(1, len(lines) + 1, stride):
        end = min(start + window - 1, len(lines))
        text = "\n".join(lines[start - 1 : end])
        if text.strip():
            chunks.append(TextChunk(start_line=start, end_line=end, text=text))
        if end == len(lines):
            break
    return chunks


def chunk_symbols(
    content: str,
    declarations: Sequence[Declaration],
    max_lines: int = MAX_SYMBOL_CHUNK_LINES,
) -> list[TextChunk]:
    """Symbol-aligned, non-overlapping chunks with gap filling for headers and comments."""
    lines = content.splitlines()
    total = len(lines)
    if total == 0:
        return []

    candidate_ranges = sorted(
        {
            (max(1, d.start_line), min(total, d.end_line))
            for d in declarations
            if d.kind != "module" and d.end_line >= d.start_line
        },
        key=lambda r: (r[1] - r[0] + 1, r[0]),
    )
    accepted: list[tuple[int, int]] = []
    for lo, hi in candidate_ranges:
        if any(max(lo, a) <= min(hi, b) for a, b in accepted):
            continue
        accepted.append((lo, hi))

    covered: set[int] = set()
    for lo, hi in accepted:
        covered.update(range(lo, hi + 1))

    for start in range(1, total + 1):
        if start in covered:
            continue
        end = start
        while end < total and (end + 1) not in covered and end - start + 1 < DEFAULT_WINDOW:
            end += 1
        accepted.append((start, end))
        covered.update(range(start, end + 1))

    chunks: list[TextChunk] = []
    for lo, hi in sorted(accepted):
        for start in range(lo, hi + 1, max_lines):
            end = min(start + max_lines - 1, hi)
            text = "\n".join(lines[start - 1 : end])
            if text.strip():
                chunks.append(TextChunk(start_line=start, end_line=end, text=text))
    return chunks
