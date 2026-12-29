from __future__ import annotations

import os
from pathlib import Path

import pytest

from repoevidence.graph.model import ChunkRecord, FileIndexData, SourceFile
from repoevidence.retrieval import dense
from repoevidence.retrieval.fuse import reciprocal_rank_fusion
from repoevidence.retrieval.lexical import ScoredChunk
from repoevidence.store.index import IndexStore, StoreError


class _FakeEmbedder:
    def __init__(self, dim: int) -> None:
        self.dim = dim

    def embed(self, documents: object, batch_size: int = 32) -> list[list[float]]:
        del batch_size
        return [[float(i + 1)] * self.dim for i, _ in enumerate(documents)]  # type: ignore[union-attr]


def test_offline_missing_model_fails_clearly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(dense, "model_is_cached", lambda *_args, **_kwargs: False)
    with pytest.raises(dense.ModelUnavailable, match="repoe model fetch"):
        dense.load_embedder(offline=True, cache_dir=tmp_path)
    assert dense.model_is_cached(cache_dir=tmp_path) is False


def test_dimension_mismatch_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dense, "load_embedder", lambda *_a, **_kw: _FakeEmbedder(3))
    with pytest.raises(dense.DenseError, match="dimension mismatch"):
        dense.embed_texts(["a", "b"], dim=4, offline=True)
    assert len(dense.embed_texts(["a", "b"], dim=3, offline=True)) == 2


def test_rrf_fusion_combines_channels() -> None:
    def chunk(path: str, score: float, reason: str) -> ScoredChunk:
        return ScoredChunk(path, 1, 2, "a" * 64, "text", score, reason)

    lexical = [chunk("a.py", 5.0, "bm25"), chunk("b.py", 3.0, "bm25")]
    vec = [chunk("b.py", 0.9, "dense"), chunk("c.py", 0.8, "dense")]
    fused = reciprocal_rank_fusion([lexical, vec], k=60)
    assert [c.path for c in fused][0] == "b.py"
    assert "bm25" in fused[0].reason and "dense" in fused[0].reason
    assert len(fused) == 3


def test_vendored_tiktoken_encoding_works_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    import tiktoken.load

    from repoevidence.retrieval.tokenizer import VENDORED_DATA_DIR, count_tokens

    assert (VENDORED_DATA_DIR / "fb374d419588a4632f3f557e76b4b70aebbca790").is_file()
    assert os.environ.get("TIKTOKEN_CACHE_DIR") == str(VENDORED_DATA_DIR)

    def blocked(_url: str) -> bytes:
        raise AssertionError("network access must not be needed for o200k_base")

    monkeypatch.setattr(tiktoken.load, "read_file", blocked)
    assert count_tokens("def alpha(): return 1") == count_tokens("def alpha(): return 1")
    assert count_tokens("def alpha(): return 1") > 0


def test_model_dim_and_dense_search_fallback(tmp_path: Path) -> None:
    assert dense.model_dim(dense.DEFAULT_MODEL) == 384
    with pytest.raises(dense.DenseError, match="Unknown embedding model"):
        dense.model_dim("not-a-real-model")
    with IndexStore(tmp_path / "empty.sqlite") as store:
        assert dense.dense_search(store, "query", offline=True) == []


def test_vec_store_roundtrip_and_dimension_enforcement(tmp_path: Path) -> None:
    with IndexStore(tmp_path / "index.sqlite") as store:
        if not store.vec_available:
            pytest.skip("sqlite-vec extension unavailable on this platform/build")
        store.configure_dense("test-model", 3)
        assert store.get_meta("embedding_dim") == "3"
        initial = FileIndexData(
            file=SourceFile("a.py", "0" * 64, 10, 1, "python"),
            symbols=(),
            edges=(),
            observations=(),
            chunks=(
                ChunkRecord("c1", "a.py", None, 1, 2, "0" * 64, "x = 1", 2),
                ChunkRecord("c2", "a.py", None, 3, 4, "0" * 64, "y = 2", 2),
            ),
        )
        store.replace_file(initial)
        store.insert_vec_chunks([("c1", (1.0, 0.0, 0.0)), ("c2", (0.0, 1.0, 0.0))])
        assert store.vec_count() == 2
        hits = store.vec_search((1.0, 0.0, 0.0))
        assert hits[0][0] == "c1"
        with pytest.raises(StoreError, match="dimension"):
            store.insert_vec_chunks([("c3", (1.0, 0.0))])

        updated = FileIndexData(
            file=SourceFile("a.py", "1" * 64, 10, 1, "python"),
            symbols=(),
            edges=(),
            observations=(),
            chunks=(ChunkRecord("c1", "a.py", None, 1, 2, "1" * 64, "x = 2", 2),),
        )
        store.replace_file(updated)
        assert store.vec_count() == 0  # old chunk vectors invalidated
        store.insert_vec_chunks([("c1", (1.0, 0.0, 0.0))])
        assert store.vec_count() == 1
