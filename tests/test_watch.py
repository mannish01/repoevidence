from __future__ import annotations

import queue
from collections.abc import Iterator
from pathlib import Path
from threading import Event, Thread

from watchfiles import Change
from watchfiles import watch as watch_files

from repoevidence.config import index_path
from repoevidence.graph.builder import build_index
from repoevidence.store.freshness import check_freshness
from repoevidence.store.index import IndexStore
from repoevidence.watch import SourceFilter, watch_and_index


def test_source_filter_excludes_index_and_non_source() -> None:
    root = Path("/tmp/opencode/fake-repo")
    filt = SourceFilter(root)
    assert filt(Change.modified, str(root / "src" / "a.py")) is True
    assert filt(Change.modified, str(root / ".repoevidence" / "index.sqlite")) is False
    assert filt(Change.modified, str(root / "README.md")) is False
    assert filt(Change.modified, str(root.parent / "outside.py")) is False


def test_watch_and_index_processes_debounced_batch(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    build_index(tmp_path)
    (tmp_path / "a.py").write_text("def alpha():\n    return 2\n", encoding="utf-8")

    def fake_watcher(*_args: object, **_kwargs: object) -> Iterator[set[tuple[Change, str]]]:
        yield {(Change.modified, str(tmp_path / "a.py"))}

    cycles = list(watch_and_index(tmp_path, watcher=fake_watcher))
    assert len(cycles) == 1
    assert cycles[0].error is None
    assert cycles[0].report is not None and cycles[0].report.changed_files == 1
    assert cycles[0].changed_paths == ("a.py",)
    with IndexStore(index_path(tmp_path)) as store:
        assert check_freshness(store, str(tmp_path)).state == "FRESH"


def test_real_watchfiles_updates_index(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    build_index(tmp_path)
    started = Event()
    stop_event = Event()
    results: queue.Queue[tuple[str, object, object]] = queue.Queue()

    def instrumented(*args: object, **kwargs: object) -> Iterator[set[tuple[Change, str]]]:
        started.set()
        yield from watch_files(*args, **kwargs)  # type: ignore[arg-type]

    def run() -> None:
        for cycle in watch_and_index(
            tmp_path, debounce_ms=100, stop_event=stop_event, watcher=instrumented
        ):
            results.put((cycle.changed_paths[0], cycle.report, cycle.error))
            stop_event.set()

    thread = Thread(target=run, daemon=True)
    thread.start()
    assert started.wait(5), "watchfiles did not start"
    (tmp_path / "a.py").write_text("def alpha():\n    return 999\n", encoding="utf-8")
    changed, report, error = results.get(timeout=10)
    thread.join(timeout=5)
    assert error is None
    assert changed == "a.py"
    assert report is not None and report.changed_files == 1
    with IndexStore(index_path(tmp_path)) as store:
        assert check_freshness(store, str(tmp_path)).state == "FRESH"
