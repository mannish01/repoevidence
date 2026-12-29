"""Token-budgeted, freshness-gated evidence assembly with 1-hop graph expansion."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from repoevidence.config import DEFAULT_BUDGET, MAX_SPANS
from repoevidence.retrieval.dense import DEFAULT_MODEL, dense_search
from repoevidence.retrieval.fuse import reciprocal_rank_fusion
from repoevidence.retrieval.lexical import ScoredChunk, search
from repoevidence.retrieval.rerank import rerank_candidates
from repoevidence.retrieval.symbols import symbol_candidates
from repoevidence.retrieval.tokenizer import count_tokens
from repoevidence.store.freshness import FreshnessReport, check_freshness
from repoevidence.store.index import IndexStore


@dataclass(frozen=True)
class EvidenceSpan:
    path: str
    start_line: int
    end_line: int
    sha256: str
    score: float
    reason: str
    snippet: str

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "sha256": self.sha256,
            "score": self.score,
            "reason": self.reason,
            "snippet": self.snippet,
        }


@dataclass(frozen=True)
class ContextResult:
    query: str
    spans: tuple[EvidenceSpan, ...]
    tokens_used: int
    budget: int
    stale: bool
    index_status: str

    def to_dict(self) -> dict[str, object]:
        return {
            "query": self.query,
            "spans": [s.to_dict() for s in self.spans],
            "tokens_used": self.tokens_used,
            "budget": self.budget,
            "stale": self.stale,
            "index_status": self.index_status,
        }


def _format(span: EvidenceSpan, text: str) -> str:
    return f"{span.path}:{span.start_line}-{span.end_line}\n{text}\n"


def _evidence(chunk: ScoredChunk) -> EvidenceSpan:
    return EvidenceSpan(
        path=chunk.path,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        sha256=chunk.sha256,
        score=chunk.score,
        reason=chunk.reason,
        snippet=chunk.text,
    )


def graph_expansion(
    store: IndexStore,
    top: list[ScoredChunk],
    max_extra: int = 24,
    scale: float | None = None,
) -> list[ScoredChunk]:
    """One-hop graph context for symbols overlapping top lexical hits."""
    extra: dict[tuple[str, int, int], ScoredChunk] = {}
    cap = scale if scale is not None else (top[0].score if top else 0.0)
    for anchor in top[:3]:
        symbols = store.symbols_in_range(anchor.path, anchor.start_line, anchor.end_line)
        for sym in symbols[:5]:
            related = [(e.dst_id, f"graph_{e.kind}_out") for e in store.edges_from(sym.id)[:10]]
            related += [(e.src_id, f"graph_{e.kind}_in") for e in store.edges_to(sym.id)[:10]]
            for target_id, reason in related:
                target = store.get_symbol(target_id)
                if target is None or target.file_path == anchor.path:
                    continue
                for chunk in store.chunks_in_range(
                    target.file_path, target.start_line, target.end_line
                ):
                    key = (chunk.file_path, chunk.start_line, chunk.end_line)
                    if key not in extra:
                        extra[key] = ScoredChunk(
                            path=chunk.file_path,
                            start_line=chunk.start_line,
                            end_line=chunk.end_line,
                            sha256=chunk.sha256,
                            text=chunk.text,
                            score=0.5 * min(anchor.score, cap),
                            reason=reason,
                        )
                    if len(extra) >= max_extra:
                        return list(extra.values())
    return list(extra.values())


def assemble_context(
    store: IndexStore,
    root: Path,
    query: str,
    budget: int = DEFAULT_BUDGET,
    max_spans: int = MAX_SPANS,
    freshness: FreshnessReport | None = None,
    profile: str = "bm25_graph",
    model: str = DEFAULT_MODEL,
    model_cache_dir: Path | None = None,
    offline: bool = False,
    rerank: bool = False,
) -> ContextResult:
    report = freshness or check_freshness(store, str(root))
    lexical = search(store, query)
    dense = (
        dense_search(store, query, model=model, cache_dir=model_cache_dir, offline=offline)
        if profile in {"auto", "hybrid", "dense_only"}
        else []
    )
    if profile == "auto":
        profile = "hybrid" if dense else "bm25_graph"
    if profile == "dense_only":
        candidates = dense
    else:
        base = reciprocal_rank_fusion([lexical, dense]) if profile == "hybrid" else lexical
        anchor = max([c.score for c in base], default=0.0)
        candidates = (
            base
            + symbol_candidates(store, root, query, anchor, report)
            + graph_expansion(store, lexical, scale=anchor)
        )
    ordered = sorted(candidates, key=lambda c: (-c.score, c.path, c.start_line, c.end_line))
    if rerank:
        ordered = rerank_candidates(query, ordered, cache_dir=model_cache_dir, offline=offline)

    stale_paths = set(report.stale_files) | set(report.missing_files)
    accepted: list[EvidenceSpan] = []
    used = 0
    for chunk in ordered:
        if len(accepted) >= max_spans:
            break
        if chunk.path in stale_paths:
            continue  # never silently serve evidence from stale or missing files
        span = _evidence(chunk)
        if any(
            span.path == prev.path
            and span.start_line <= prev.end_line
            and prev.start_line <= span.end_line
            for prev in accepted
        ):
            continue
        tokens = count_tokens(_format(span, chunk.text))
        if used + tokens > budget:
            continue
        accepted.append(span)
        used += tokens

    return ContextResult(
        query=query,
        spans=tuple(accepted),
        tokens_used=used,
        budget=budget,
        stale=report.state != "FRESH",
        index_status=report.state,
    )
