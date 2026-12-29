from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from repoevidence.cli import main


def test_index_symbols_query_status_and_strict(tmp_path: Path) -> None:
    (tmp_path / "calc.py").write_text(
        "def compute_total(items):\n    return sum(items)\n", encoding="utf-8"
    )
    runner = CliRunner()
    assert runner.invoke(main, ["index", str(tmp_path)]).exit_code == 0

    syms = runner.invoke(main, ["symbols", str(tmp_path), "--name", "compute_total"])
    assert syms.exit_code == 0 and "compute_total [function]" in syms.output

    q = runner.invoke(main, ["query", str(tmp_path), "compute_total", "--format", "json"])
    assert q.exit_code == 0
    data = json.loads(q.output)
    assert data["index_status"] == "FRESH" and data["spans"]

    st = runner.invoke(main, ["status", str(tmp_path), "--strict", "--json"])
    assert st.exit_code == 0 and json.loads(st.output)["state"] == "FRESH"

    again = runner.invoke(main, ["index", str(tmp_path)])
    assert again.exit_code == 0 and "Unchanged: 0 changed" in again.output

    (tmp_path / "calc.py").write_text("def compute_total(items):\n    return 0\n", encoding="utf-8")
    inc = runner.invoke(main, ["index", str(tmp_path)])
    assert inc.exit_code == 0 and "Incremental: 1 changed" in inc.output
    assert runner.invoke(main, ["status", str(tmp_path), "--strict"]).exit_code == 0

    (tmp_path / "calc.py").write_text(
        "def compute_total(items):\n    return 42\n", encoding="utf-8"
    )
    stale = runner.invoke(main, ["status", str(tmp_path), "--strict"])
    assert stale.exit_code == 3 and "STALE" in stale.output


def test_global_cache_dir_overrides_index_location(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def total(items):\n    return sum(items)\n", encoding="utf-8")
    cache = tmp_path / "shared-index"
    runner = CliRunner()
    assert runner.invoke(main, ["--cache-dir", str(cache), "index", str(repo)]).exit_code == 0
    assert (cache / "index.sqlite").is_file()
    assert not (repo / ".repoevidence").exists()
    status = runner.invoke(main, ["--cache-dir", str(cache), "status", str(repo), "--strict"])
    assert status.exit_code == 0 and "FRESH" in status.output
    query = runner.invoke(
        main, ["--cache-dir", str(cache), "query", str(repo), "total", "--format", "json"]
    )
    assert query.exit_code == 0 and json.loads(query.output)["spans"]


def test_missing_index_gives_clean_error(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, ["status", str(tmp_path)])
    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert "No index found" in result.output
