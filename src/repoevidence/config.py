"""Paths and defaults shared by CLI, indexer and MCP server."""

from __future__ import annotations

from pathlib import Path

INDEX_DIR = ".repoevidence"
INDEX_FILE = "index.sqlite"
DEFAULT_EXTENSIONS = (
    ".py",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".go",
    ".rs",
)
DEFAULT_BUDGET = 1200
MAX_SPANS = 12


def index_dir(root: Path, cache_dir: Path | None = None) -> Path:
    """Return the index directory; --cache-dir overrides the default .repoevidence."""
    return cache_dir.resolve() if cache_dir is not None else root.resolve() / INDEX_DIR


def index_path(root: Path, cache_dir: Path | None = None) -> Path:
    return index_dir(root, cache_dir) / INDEX_FILE
