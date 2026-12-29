"""O(changed files) freshness checks against on-disk source hashes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from repoevidence.parse.discovery import discover_paths
from repoevidence.store.index import IndexStore


@dataclass(frozen=True)
class FreshnessReport:
    state: str  # FRESH | STALE | PARTIAL | UNINDEXED
    stale_files: tuple[str, ...]
    missing_files: tuple[str, ...]
    new_files: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return self.state == "FRESH"


def check_freshness(
    store: IndexStore, root: str, extensions: tuple[str, ...] = (".py",)
) -> FreshnessReport:
    root_path = Path(root).resolve()
    indexed = {f.path: f.sha256 for f in store.iter_files()}
    stored = store.get_meta("extensions")
    if stored:
        extensions = tuple(ext for ext in stored.split(",") if ext)
    elif indexed:
        extensions = tuple(sorted({Path(p).suffix.lower() for p in indexed if Path(p).suffix}))
    if not indexed:
        return FreshnessReport("UNINDEXED", (), (), ())

    current_paths = {p.as_posix() for p in discover_paths(root_path, extensions)}
    stale: list[str] = []
    for rel, digest in indexed.items():
        path = root_path / rel
        if (
            rel not in current_paths
            or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            stale.append(rel)

    missing = tuple(sorted(set(indexed) - current_paths))
    new = tuple(sorted(current_paths - set(indexed)))
    state = "FRESH" if not stale and not new else ("PARTIAL" if new else "STALE")
    return FreshnessReport(state, tuple(sorted(stale)), missing, new)
