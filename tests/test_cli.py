from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from repoevidence import __version__
from repoevidence.cli import main


def test_version_and_help() -> None:
    runner = CliRunner()
    assert __version__ in runner.invoke(main, ["--version"]).output
    assert "bench" in runner.invoke(main, ["--help"]).output


def test_bench_on_synthetic_fixture(tmp_path: Path) -> None:
    benchmarks = tmp_path / "benchmarks"
    (benchmarks / "fixtures").mkdir(parents=True)
    (benchmarks / "gold").mkdir()
    manifest = {
        "id": "tiny",
        "repo": "example/tiny",
        "commit": "a" * 40,
        "sha256": "b" * 64,
        "license": "MIT",
        "language": "Python",
        "extensions": [".py"],
        "gold_file": "tiny.jsonl",
    }
    (benchmarks / "fixtures" / "tiny.json").write_text(json.dumps(manifest), encoding="utf-8")
    (benchmarks / "gold" / "tiny.jsonl").write_text(
        json.dumps(
            {
                "id": "t1",
                "fixture": "tiny",
                "query": "compute_total",
                "type": "exact_symbol",
                "required_spans": [{"path": "calc.py", "start_line": 1, "end_line": 2}],
                "distractor_paths": [],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    cache = tmp_path / "cache"
    root = cache / "tiny" / manifest["commit"]
    root.mkdir(parents=True)
    (root / ".repoevidence-fixture-ok").write_text("ok\n", encoding="utf-8")
    (root / "calc.py").write_text(
        "def compute_total(items):\n    return sum(items)\n", encoding="utf-8"
    )

    runner = CliRunner()
    base = ["--benchmarks-dir", str(benchmarks), "--cache-dir", str(cache), "--fixture", "tiny"]
    assert runner.invoke(main, ["bench", "--validate-gold", *base]).exit_code == 0

    out = tmp_path / "results.json"
    result = runner.invoke(main, ["bench", "--suite", "smoke", "--json", str(out), *base])
    assert result.exit_code == 0, result.output
    assert "bm25_only" in result.output
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["meta"]["query_count"] == 1
    assert report["aggregates"]["bm25_only"]["overall"]["recall@10"] == 1.0
