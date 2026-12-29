"""Reproducible incremental-vs-full wall-time and parity benchmark."""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from repoevidence.config import index_path
from repoevidence.graph.builder import build_index
from repoevidence.graph.incremental import update_index
from repoevidence.store.index import IndexStore

INCREMENTALITY_THRESHOLD = 0.05


def _first_source(root: Path, extensions: tuple[str, ...]) -> Path | None:
    for path in sorted(root.rglob("*")):
        if (
            path.is_file()
            and not path.is_symlink()
            and path.suffix in extensions
            and ".repoevidence" not in path.parts
        ):
            return path
    return None


def measure_incremental_ratio(
    fixture_root: Path,
    extensions: tuple[str, ...],
    *,
    threshold: float = INCREMENTALITY_THRESHOLD,
) -> dict[str, Any]:
    """Time a full build, a one-file edit incremental update, and check structural parity."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        shutil.copytree(fixture_root, root, ignore=shutil.ignore_patterns(".repoevidence", ".git"))
        started = time.perf_counter()
        build_index(root, extensions=extensions)
        full_s = time.perf_counter() - started

        target = _first_source(root, extensions)
        if target is None:
            raise ValueError(f"No source file matching {extensions} in {fixture_root}")
        target.write_text(
            target.read_text(encoding="utf-8") + "\n// incremental benchmark edit\n",
            encoding="utf-8",
        )
        started = time.perf_counter()
        report = update_index(root, extensions=extensions)
        incremental_s = time.perf_counter() - started

        with IndexStore(index_path(root)) as db:
            incremental_snapshot = db.snapshot()
        build_index(root, extensions=extensions)
        with IndexStore(index_path(root)) as db:
            full_snapshot = db.snapshot()

        ratio = incremental_s / full_s if full_s else 0.0
        parity = sum(len(incremental_snapshot[k]) - len(full_snapshot[k]) for k in full_snapshot)
        return {
            "fixture_root": str(fixture_root),
            "edited_file": target.relative_to(root).as_posix(),
            "full_s": round(full_s, 4),
            "incremental_s": round(incremental_s, 4),
            "incremental_ratio": round(ratio, 4),
            "threshold": threshold,
            "pass": ratio <= threshold,
            "reprocessed_files": report.reprocessed_files,
            "correctness_parity": parity,
        }
