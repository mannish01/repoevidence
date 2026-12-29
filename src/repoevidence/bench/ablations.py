"""Slice 3 dense/hybrid ablation engines sharing the exact budgeted evidence assembly."""

from __future__ import annotations

from pathlib import Path

from repoevidence.bench.metrics import ReturnedSpan
from repoevidence.config import DEFAULT_BUDGET, MAX_SPANS, index_path
from repoevidence.graph.builder import build_index
from repoevidence.retrieval.assemble import assemble_context
from repoevidence.store.index import IndexStore


class AblationEngine:
    """Run one retrieval profile against a locally built dense index."""

    smoke_only_fixture = "small-py"
    requires_dense = True

    def __init__(
        self,
        root: Path,
        extensions: tuple[str, ...],
        profile: str = "hybrid",
    ) -> None:
        self.root = root.resolve()
        self.profile = profile
        self.rerank = False
        db_path = index_path(self.root)
        needs_dense = True
        if db_path.is_file():
            check = IndexStore(db_path)
            check.open(create=False)
            needs_dense = not check.vec_available or check.vec_count() < len(
                list(check.iter_chunks())
            )
            check.close()
        if needs_dense:
            build_index(self.root, extensions=extensions, dense=True, offline=True)
        self.store = IndexStore(db_path)
        self.store.open(create=False)

    def retrieve(self, query: str) -> tuple[list[ReturnedSpan], int]:
        result = assemble_context(
            self.store,
            self.root,
            query,
            budget=DEFAULT_BUDGET,
            max_spans=MAX_SPANS,
            profile=self.profile,
            offline=True,
            rerank=self.rerank,
        )
        return (
            [
                ReturnedSpan(
                    path=s.path,
                    start_line=s.start_line,
                    end_line=s.end_line,
                    sha256=s.sha256,
                    score=s.score,
                    reason=s.reason,
                )
                for s in result.spans
            ],
            result.tokens_used,
        )

    def close(self) -> None:
        self.store.close()


class DenseOnlyEngine(AblationEngine):
    def __init__(self, root: Path, extensions: tuple[str, ...]) -> None:
        super().__init__(root, extensions, profile="dense_only")


class HybridRrfEngine(AblationEngine):
    def __init__(self, root: Path, extensions: tuple[str, ...]) -> None:
        super().__init__(root, extensions, profile="hybrid")


class HybridRerankEngine(AblationEngine):
    def __init__(self, root: Path, extensions: tuple[str, ...]) -> None:
        super().__init__(root, extensions, profile="hybrid")
        self.rerank = True
        from repoevidence.retrieval.rerank import fetch_reranker, rerank_is_cached

        if not rerank_is_cached():
            fetch_reranker()
