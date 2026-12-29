"""Reciprocal rank fusion (RRF) for lexical and dense retrieval channels."""

from __future__ import annotations

from collections.abc import Sequence

from repoevidence.retrieval.lexical import ScoredChunk

DEFAULT_K = 60


def reciprocal_rank_fusion(
    rankings: list[list[ScoredChunk]],
    k: int = DEFAULT_K,
    weights: Sequence[float] | None = None,
) -> list[ScoredChunk]:
    """Fuse ranked lists by weighted RRF, preserving the highest-ranked chunk payload."""
    scales = list(weights) if weights is not None else [1.0] * len(rankings)
    fused: dict[tuple[str, int, int], tuple[float, ScoredChunk, list[str]]] = {}
    for ranking, scale in zip(rankings, scales, strict=True):
        for position, chunk in enumerate(ranking, start=1):
            key = (chunk.path, chunk.start_line, chunk.end_line)
            contribution = scale / (k + position)
            if key not in fused:
                fused[key] = (contribution, chunk, [chunk.reason])
            else:
                score, existing, reasons = fused[key]
                fused[key] = (
                    score + contribution,
                    existing,
                    reasons if chunk.reason in reasons else [*reasons, chunk.reason],
                )
    ordered = sorted(fused.values(), key=lambda item: (-item[0], item[1].path, item[1].start_line))
    return [
        ScoredChunk(
            path=chunk.path,
            start_line=chunk.start_line,
            end_line=chunk.end_line,
            sha256=chunk.sha256,
            text=chunk.text,
            score=score,
            reason="rrf(" + ",".join(reasons) + ")",
        )
        for score, chunk, reasons in ordered
    ]
