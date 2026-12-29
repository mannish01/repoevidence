from __future__ import annotations

import hashlib
from pathlib import Path

from repoevidence.bench.chunking import chunk_repository, chunk_text


def test_chunk_text_windows_and_digest() -> None:
    content = "\n".join(f"line {i}" for i in range(1, 26))
    digest = hashlib.sha256(content.encode()).hexdigest()
    chunks = chunk_text("a.py", content, digest, window=10, stride=5)

    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 10
    assert chunks[1].start_line == 6
    assert chunks[-1].end_line == 25
    assert all(c.sha256 == digest for c in chunks)
    assert "line 1\n" in chunks[0].text


def test_chunk_repository_is_deterministic_and_excludes_cache(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n" * 12, encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "dep.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / ".repoevidence").mkdir()
    (tmp_path / ".repoevidence" / "index.py").write_text("z = 3\n", encoding="utf-8")

    first = chunk_repository(tmp_path, (".py",), window=5, stride=5)
    second = chunk_repository(tmp_path, (".py",), window=5, stride=5)
    assert first == second
    assert first and all(c.path == "src/a.py" for c in first)
