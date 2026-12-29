"""Debounced watch-mode index updates backed by watchfiles."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from watchfiles import Change
from watchfiles import watch as watch_files

from repoevidence.config import DEFAULT_EXTENSIONS
from repoevidence.graph.incremental import IncrementalReport, update_index

EXCLUDED_DIRS = frozenset({".repoevidence", ".git", "__pycache__", ".venv", "node_modules"})


@dataclass(frozen=True)
class WatchCycle:
    changed_paths: tuple[str, ...]
    report: IncrementalReport | None = None
    error: str | None = None


class SourceFilter:
    """Accept only source files with configured extensions outside internal directories."""

    def __init__(self, root: Path, extensions: tuple[str, ...] = DEFAULT_EXTENSIONS) -> None:
        self.root = root.resolve()
        self.extensions = extensions

    def __call__(self, change: Change, path: str) -> bool:
        del change
        candidate = Path(path)
        if candidate.suffix.lower() not in self.extensions:
            return False
        try:
            relative = candidate.resolve().relative_to(self.root)
        except ValueError:
            return False
        return not any(part in EXCLUDED_DIRS for part in relative.parts)


def watch_and_index(
    root: Path,
    *,
    debounce_ms: int = 300,
    stop_event: Event | None = None,
    max_cycles: int | None = None,
    extensions: tuple[str, ...] = DEFAULT_EXTENSIONS,
    cache_dir: Path | None = None,
    watcher: Callable[..., Iterator[set[tuple[Change, str]]]] = watch_files,
) -> Iterator[WatchCycle]:
    """Yield one cycle per debounced batch of source changes."""
    resolved = root.resolve()
    source_filter = SourceFilter(resolved, extensions)
    events = watcher(
        resolved,
        watch_filter=source_filter,
        debounce=debounce_ms,
        stop_event=stop_event,
    )
    for cycles, batch in enumerate(events, start=1):
        paths = tuple(
            sorted({Path(p).resolve().relative_to(resolved).as_posix() for _, p in batch})
        )
        try:
            report: IncrementalReport | None = update_index(
                resolved, extensions=extensions, cache_dir=cache_dir
            )
            error = None
        except (OSError, ValueError, RuntimeError) as exc:
            report, error = None, str(exc)
        yield WatchCycle(changed_paths=paths, report=report, error=error)
        if max_cycles is not None and cycles >= max_cycles:
            return
