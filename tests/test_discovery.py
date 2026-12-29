from __future__ import annotations

from pathlib import Path

import pytest

from repoevidence.parse.discovery import DiscoveryError, discover_paths, read_discovered


def test_gitignore_and_excludes(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("ignored.py\nbuild/\n", encoding="utf-8")
    (tmp_path / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "gen.py").write_text("x = 3\n", encoding="utf-8")
    (tmp_path / ".repoevidence").mkdir()
    (tmp_path / ".repoevidence" / "cache.py").write_text("x = 4\n", encoding="utf-8")

    paths = discover_paths(tmp_path, (".py",))
    assert [p.as_posix() for p in paths] == ["keep.py"]
    discovered = read_discovered(tmp_path)
    assert discovered[0].source.language == "python"
    assert discovered[0].content.strip() == b"x = 1"
    assert discovered[0].source.sha256 and len(discovered[0].source.sha256) == 64


def test_symlinks_are_skipped(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "link.py").symlink_to(outside)
    (tmp_path / "real.py").write_text("y = 2\n", encoding="utf-8")
    assert [p.as_posix() for p in discover_paths(tmp_path, (".py",))] == ["real.py"]


def test_missing_root_raises(tmp_path: Path) -> None:
    with pytest.raises(DiscoveryError):
        discover_paths(tmp_path / "nope", (".py",))
