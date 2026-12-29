"""Adapter exposing the real Slice 1 index/retrieval engine to the benchmark harness."""

from __future__ import annotations

from pathlib import Path

from repoevidence.bench.metrics import ReturnedSpan
from repoevidence.config import DEFAULT_BUDGET, MAX_SPANS, index_path
from repoevidence.graph.builder import build_index
from repoevidence.retrieval.assemble import assemble_context
from repoevidence.store.freshness import check_freshness
from repoevidence.store.index import IndexStore


class Slice1Engine:
    """Index a fixture with all active language adapters and run bm25_graph retrieval."""

    def __init__(self, root: Path, extensions: tuple[str, ...]) -> None:
        self.root = root.resolve()
        db_path = index_path(self.root)
        needs_build = True
        if db_path.is_file():
            probe = IndexStore(db_path)
            probe.open(create=False)
            needs_build = not check_freshness(probe, str(self.root), extensions).ok
            probe.close()
        if needs_build:
            build_index(self.root, extensions=extensions)
        self.store = IndexStore(db_path)
        self.store.open(create=False)

    @classmethod
    def supports(cls, extensions: tuple[str, ...]) -> bool:
        return True

    def retrieve(self, query: str) -> tuple[list[ReturnedSpan], int]:
        result = assemble_context(
            self.store, self.root, query, budget=DEFAULT_BUDGET, max_spans=MAX_SPANS
        )
        spans = [
            ReturnedSpan(
                path=s.path,
                start_line=s.start_line,
                end_line=s.end_line,
                sha256=s.sha256,
                score=s.score,
                reason=s.reason,
            )
            for s in result.spans
        ]
        return spans, result.tokens_used

    def close(self) -> None:
        self.store.close()
