from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path

from repoevidence.config import index_path
from repoevidence.graph.builder import build_index
from repoevidence.graph.incremental import IncrementalReport, update_index
from repoevidence.store.index import IndexStore

BASE = "class Base:\n    def help(self, x):\n        return x\n"
CHILD = (
    "from .base import Base\n\n"
    "class Child(Base):\n"
    "    def run(self, x):\n"
    "        return Base().help(x)\n"
)
MAIN = "from .child import Child\n\ndef go(x):\n    return Child().run(x)\n"
UNRELATED = "def untouched(value):\n    return value + 1\n"


def _seed(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "base.py").write_text(BASE, encoding="utf-8")
    (root / "child.py").write_text(CHILD, encoding="utf-8")
    (root / "main.py").write_text(MAIN, encoding="utf-8")
    (root / "unrelated.py").write_text(UNRELATED, encoding="utf-8")
    build_index(root)


def _parity(operation: Callable[[Path], None]) -> tuple[IncrementalReport, bool]:
    """Compare incremental update with a full rebuild of the same root (same repo_id)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        _seed(root)
        operation(root)
        report = update_index(root)
        with IndexStore(index_path(root)) as db:
            incremental = db.snapshot()
        build_index(root)
        with IndexStore(index_path(root)) as db:
            full = db.snapshot()
        return report, incremental == full


def test_incremental_add_edit_delete_rename_have_full_parity() -> None:
    def edit_base(root: Path) -> None:
        (root / "base.py").write_text(
            "class Base:\n    def assist(self, x):\n        return x + 1\n", encoding="utf-8"
        )

    def add_file(root: Path) -> None:
        (root / "new.py").write_text(
            "from .base import Base\n\ndef use(x):\n    return Base().help(x)\n", encoding="utf-8"
        )

    def rename_base(root: Path) -> None:
        (root / "base.py").rename(root / "core.py")
        (root / "child.py").write_text(
            CHILD.replace("from .base import Base", "from .core import Base"),
            encoding="utf-8",
        )

    def delete_child(root: Path) -> None:
        (root / "child.py").unlink()

    for operation in (edit_base, add_file, rename_base, delete_child):
        report, equal = _parity(operation)
        assert equal, f"incremental parity failed for {operation.__name__}"
        assert report.full is False and report.changed_files > 0


def test_benchmark_incremental_ratio_on_small_repo(tmp_path: Path) -> None:
    from repoevidence.bench.incremental import measure_incremental_ratio

    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    measured = measure_incremental_ratio(tmp_path, (".py",))
    assert measured["correctness_parity"] == 0
    assert measured["reprocessed_files"] == 1
    assert 0 <= measured["incremental_ratio"] <= 1


def test_unrelated_edit_reprocesses_only_one_file() -> None:
    report, equal = _parity(
        lambda root: (root / "unrelated.py").write_text(
            "def untouched(value):\n    return value + 2\n", encoding="utf-8"
        )
    )
    assert equal
    assert report.changed_files == 1
    assert report.reprocessed_files == 1
