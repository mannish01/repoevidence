from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from repoevidence.cli import main
from repoevidence.graph.builder import build_index
from repoevidence.impact import analyze_diff, parse_unified_diff
from repoevidence.store.freshness import check_freshness
from repoevidence.store.index import IndexStore


def _seed(root: Path) -> None:
    (root / "base.py").write_text(
        "class Base:\n    def help(self, x):\n        return x\n", encoding="utf-8"
    )
    (root / "child.py").write_text(
        "from .base import Base\n\n"
        "class Child(Base):\n"
        "    def run(self, x):\n"
        "        return Base().help(x)\n",
        encoding="utf-8",
    )
    (root / "tests").mkdir()
    (root / "tests" / "test_child.py").write_text(
        "from child import Child\n\ndef test_run():\n    return Child().run(1)\n",
        encoding="utf-8",
    )
    build_index(root)


def test_parse_unified_diff_ranges() -> None:
    diff = "--- a/base.py\n+++ b/base.py\n@@ -1,3 +1,4 @@\n class Base:\n@@ -10,0 +11 @@\n+extra\n"
    assert [(c.path, c.start_line, c.end_line) for c in parse_unified_diff(diff)] == [
        ("base.py", 1, 4),
        ("base.py", 11, 11),
    ]


def test_impact_reports_reverse_dependencies_with_hashes() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        root.mkdir()
        _seed(root)
        diff = (
            "--- a/base.py\n+++ b/base.py\n@@ -2,1 +2,1 @@\n"
            "-    def help(self, x):\n+    def help(self, x, y=0):\n"
        )
        runner = CliRunner()
        result = runner.invoke(
            main, ["impact", str(root), "--diff", "-", "--format", "json"], input=diff
        )
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["index_status"] == "FRESH"
        assert data["changed_files"] == ["base.py"]
        affected = data["affected"]
        assert any(i["path"] == "child.py" and i["reason"] == "calls" for i in affected)
        assert any(i["is_test"] and i["path"] == "tests/test_child.py" for i in affected)
        assert all(len(i["sha256"]) == 64 and i["provenance"] == "syntactic" for i in affected)


def test_review_summary_is_read_only_and_evidence_backed(tmp_path: Path) -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        root.mkdir()
        _seed(root)
        diff = (
            "--- a/base.py\n+++ b/base.py\n@@ -2,1 +2,1 @@\n"
            "-    def help(self, x):\n+    def help(self, x, y=0):\n"
        )
        result = CliRunner().invoke(
            main, ["review", str(root), "--diff", "-", "--format", "json"], input=diff
        )
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert data["direct_callers"] >= 1
        assert data["affected_tests"] >= 1
        assert all(len(e["sha256"]) == 64 for e in data["evidence"])


def test_stale_evidence_excluded_from_impact(tmp_path: Path) -> None:
    _seed(tmp_path)
    (tmp_path / "child.py").write_text(
        "from .base import Base\n\nclass Child(Base):\n    def run(self, x):\n        return 0\n",
        encoding="utf-8",
    )
    diff = (
        "--- a/base.py\n+++ b/base.py\n@@ -2,1 +2,1 @@\n"
        "-    def help(self, x):\n+    def help(self, x, y=0):\n"
    )
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        assert check_freshness(store, str(tmp_path)).state == "STALE"
        report = analyze_diff(store, str(tmp_path), diff)
        assert report.index_status == "STALE"
        assert all(item.path != "child.py" for item in report.affected)
