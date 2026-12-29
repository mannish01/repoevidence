from __future__ import annotations

from pathlib import Path

import pytest

from repoevidence.graph.model import ChunkRecord, FileIndexData, SourceFile, SymbolRecord
from repoevidence.store.index import IndexStore, StoreError
from repoevidence.store.schema import SCHEMA_VERSION


def _data(path: str = "a.py", digest: str = "0" * 64) -> FileIndexData:
    sym = SymbolRecord(
        id="sym1",
        file_path=path,
        qualified_name="pkg.a.f",
        kind="function",
        start_line=1,
        end_line=2,
        start_byte=0,
        end_byte=20,
        node_path="0",
        signature_hash="abc",
    )
    chunk = ChunkRecord(
        id="chunk1",
        file_path=path,
        symbol_id="sym1",
        start_line=1,
        end_line=2,
        sha256=digest,
        text="def f():\n    return 1",
        token_count=8,
    )
    return FileIndexData(
        file=SourceFile(path, digest, 20, 123, "python"),
        symbols=(sym,),
        edges=(),
        observations=(),
        chunks=(chunk,),
    )


def test_schema_open_and_transaction_rollback(tmp_path: Path) -> None:
    db_path = tmp_path / ".repoevidence" / "index.sqlite"
    with IndexStore(db_path) as store:
        assert store.get_meta("schema_version") == str(SCHEMA_VERSION)
        store.set_meta("repo_id", "abc")
        with pytest.raises(RuntimeError), store.transaction() as conn:
            conn.execute("INSERT INTO index_meta(key, value) VALUES ('temp', '1')")
            raise RuntimeError("boom")
        assert store.get_meta("temp") is None
        assert store.get_meta("repo_id") == "abc"


def test_replace_file_removes_old_fts_and_rows(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.replace_file(_data())
        assert list(store.iter_files())[0].sha256 == "0" * 64
        hits = store.fts_search('"return"')
        assert len(hits) == 1
        assert hits[0]["path"] == "a.py"

        updated = _data(digest="1" * 64)
        from dataclasses import replace

        store.replace_file(
            replace(
                updated,
                chunks=(
                    replace(
                        updated.chunks[0],
                        id="chunk2",
                        sha256="1" * 64,
                        text="def f():\n    return 2",
                    ),
                ),
            )
        )
        assert list(store.iter_chunks())[0].id == "chunk2"
        hits = store.fts_search('"return"')
        assert len(hits) == 1 and hits[0]["sha256"] == "1" * 64
        store.delete_file("a.py")
        assert list(store.iter_files()) == []
        assert store.fts_search('"return"') == []


def test_open_missing_read_only_raises(tmp_path: Path) -> None:
    store = IndexStore(tmp_path / "missing.sqlite")
    with pytest.raises(StoreError):
        store.open(create=False)
