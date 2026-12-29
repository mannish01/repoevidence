"""Deterministic line-window chunking with file content hashes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from repoevidence.retrieval.chunking import DEFAULT_STRIDE, DEFAULT_WINDOW, chunk_lines

EXCLUDE_DIRS = frozenset(
    {".git", "node_modules", "vendor", "testdata", "__pycache__", ".venv", "dist", "build"}
)


@dataclass(frozen=True)
class Chunk:
    path: str
    start_line: int
    end_line: int
    sha256: str
    text: str


def chunk_text(
    path: str,
    content: str,
    sha256: str,
    window: int = DEFAULT_WINDOW,
    stride: int = DEFAULT_STRIDE,
) -> list[Chunk]:
    return [
        Chunk(path=path, start_line=c.start_line, end_line=c.end_line, sha256=sha256, text=c.text)
        for c in chunk_lines(content, window=window, stride=stride)
    ]


def iter_source_files(root: Path, extensions: tuple[str, ...]) -> list[Path]:
    root = root.resolve()
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in extensions:
            continue
        rel = path.relative_to(root)
        if any(part in EXCLUDE_DIRS or part.startswith(".repoevidence") for part in rel.parts):
            continue
        files.append(path)
    return sorted(files)


def chunk_repository(
    root: Path,
    extensions: tuple[str, ...],
    window: int = DEFAULT_WINDOW,
    stride: int = DEFAULT_STRIDE,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in iter_source_files(root, extensions):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        content = raw.decode("utf-8", errors="replace")
        rel = path.relative_to(root.resolve()).as_posix()
        chunks.extend(chunk_text(rel, content, digest, window=window, stride=stride))
    return chunks
