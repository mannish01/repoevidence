"""Gitignore-aware, symlink-safe source file discovery."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import pathspec

from repoevidence.config import DEFAULT_EXTENSIONS
from repoevidence.graph.model import SourceFile

DEFAULT_EXCLUDES = frozenset(
    {
        ".git",
        ".repoevidence",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "vendor",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)

LANGUAGE_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".go": "go",
    ".rs": "rust",
}


class DiscoveryError(Exception):
    """Raised when a path is unsafe or unreadable."""


@dataclass(frozen=True)
class DiscoveredFile:
    source: SourceFile
    content: bytes


def _load_gitignore(root: Path) -> pathspec.GitIgnoreSpec:
    lines: list[str] = ["*.pyc", "__pycache__/"]
    for candidate in (root / ".gitignore", root / ".repoevidenceignore"):
        if candidate.is_file() and not candidate.is_symlink():
            lines.extend(candidate.read_text(encoding="utf-8", errors="replace").splitlines())
    return pathspec.GitIgnoreSpec.from_lines(lines)


def discover_paths(root: Path, extensions: tuple[str, ...]) -> list[Path]:
    """Return sorted, safe relative paths under root matching extensions."""
    root = root.resolve()
    if not root.is_dir():
        raise DiscoveryError(f"Not a directory: {root}")
    spec = _load_gitignore(root)
    found: list[Path] = []
    for path in root.rglob("*"):
        if path.is_symlink():
            continue
        if not path.is_file() or path.suffix not in extensions:
            continue
        rel = path.relative_to(root)
        parts = rel.parts
        if any(part in DEFAULT_EXCLUDES for part in parts):
            continue
        if spec.match_file(rel.as_posix()):
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise DiscoveryError(f"Escaping path refused: {rel}")
        found.append(rel)
    return sorted(found)


def read_discovered(root: Path, extensions: tuple[str, ...] | None = None) -> list[DiscoveredFile]:
    root = root.resolve()
    exts = extensions if extensions is not None else DEFAULT_EXTENSIONS
    result: list[DiscoveredFile] = []
    for rel in discover_paths(root, exts):
        path = root / rel
        raw = path.read_bytes()
        stat = path.stat()
        result.append(
            DiscoveredFile(
                source=SourceFile(
                    path=rel.as_posix(),
                    sha256=hashlib.sha256(raw).hexdigest(),
                    size=stat.st_size,
                    mtime_ns=stat.st_mtime_ns,
                    language=LANGUAGE_BY_EXT.get(path.suffix, "unknown"),
                ),
                content=raw,
            )
        )
    return result
