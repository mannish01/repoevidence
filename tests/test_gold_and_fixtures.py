from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from repoevidence.bench.fixtures import FixtureError, _safe_extract, load_manifests, sha256_file
from repoevidence.bench.gold import GoldError, load_gold, validate_gold

BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"


def test_manifests_are_well_formed() -> None:
    manifests = load_manifests(BENCHMARKS)
    assert {m.id for m in manifests} == {"small-py", "med-ts", "large-go"}
    for m in manifests:
        assert len(m.sha256) == 64
        assert len(m.commit) == 40
        assert m.tarball_url.startswith("https://github.com/")


def test_load_and_validate_gold(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n" * 10, encoding="utf-8")
    path = tmp_path / "gold.jsonl"
    path.write_text(
        json.dumps(
            {
                "id": "q1",
                "fixture": "fx",
                "query": "x",
                "type": "exact_symbol",
                "required_spans": [{"path": "a.py", "start_line": 1, "end_line": 5}],
                "distractor_paths": [],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    queries = load_gold(path)
    assert validate_gold(queries, tmp_path, "fx") == []
    assert validate_gold(queries, tmp_path, "other")
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(GoldError):
        load_gold(bad)


def test_gold_validation_rejects_escape_and_bad_lines(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    queries = load_gold_from(
        tmp_path,
        [
            {
                "id": "q1",
                "fixture": "fx",
                "query": "x",
                "type": "exact_symbol",
                "required_spans": [{"path": "../outside.py", "start_line": 1, "end_line": 1}],
            },
            {
                "id": "q2",
                "fixture": "fx",
                "query": "x",
                "type": "exact_symbol",
                "required_spans": [{"path": "a.py", "start_line": 1, "end_line": 99}],
            },
        ],
    )
    errors = validate_gold(queries, tmp_path, "fx")
    assert len(errors) == 2


def load_gold_from(tmp_path: Path, rows: list[dict[str, object]]):
    path = tmp_path / "gold.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return load_gold(path)


def test_checksum_and_safe_extract(tmp_path: Path) -> None:
    file = tmp_path / "blob.txt"
    file.write_bytes(b"hello")
    assert sha256_file(file) == hashlib.sha256(b"hello").hexdigest()

    archive = tmp_path / "evil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo(name="../escape.txt")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(FixtureError, match="Unsafe tar member"):
        _safe_extract(archive, tmp_path / "dest")
