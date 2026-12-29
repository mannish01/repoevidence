"""Retrieval metrics with deterministic bootstrap confidence intervals."""

from __future__ import annotations

import hashlib
import random
import re
from dataclasses import dataclass
from pathlib import Path

from repoevidence.bench.gold import GoldQuery, SpanRef

TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


@dataclass(frozen=True)
class ReturnedSpan:
    path: str
    start_line: int
    end_line: int
    sha256: str
    score: float
    reason: str


def overlap_ratio(returned: ReturnedSpan, required: SpanRef) -> float:
    if returned.path != required.path:
        return 0.0
    lo = max(returned.start_line, required.start_line)
    hi = min(returned.end_line, required.end_line)
    intersection = max(0, hi - lo + 1)
    required_len = required.end_line - required.start_line + 1
    return intersection / required_len


def is_hit(returned: ReturnedSpan, required: SpanRef) -> bool:
    return overlap_ratio(returned, required) >= 0.5


def recall_at_k(spans: list[ReturnedSpan], required: tuple[SpanRef, ...], k: int) -> float:
    if not required:
        return 0.0
    top = spans[:k]
    hits = sum(any(is_hit(span, ref) for span in top) for ref in required)
    return hits / len(required)


def mrr_at_k(spans: list[ReturnedSpan], required: tuple[SpanRef, ...], k: int) -> float:
    top = spans[:k]
    for rank, span in enumerate(top, start=1):
        if any(is_hit(span, ref) for ref in required):
            return 1.0 / rank
    return 0.0


def evidence_validity(spans: list[ReturnedSpan], root: Path) -> float:
    """Fraction of returned spans whose sha256 still matches the on-disk file."""
    if not spans:
        return 1.0
    valid = 0
    for span in spans:
        target = (root / span.path).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file():
            continue
        if hashlib.sha256(target.read_bytes()).hexdigest() == span.sha256:
            valid += 1
    return valid / len(spans)


def distractor_rate(spans: list[ReturnedSpan], distractor_paths: tuple[str, ...]) -> float:
    if not spans or not distractor_paths:
        return 0.0
    return sum(span.path in distractor_paths for span in spans) / len(spans)


def bootstrap_ci(values: list[float], iterations: int = 1000, seed: int = 42) -> list[float]:
    if not values:
        return [0.0, 0.0]
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(values) for _ in values) / len(values) for _ in range(iterations))
    lo = means[int(0.025 * iterations)]
    hi = means[min(iterations - 1, int(0.975 * iterations))]
    return [round(lo, 4), round(hi, 4)]


@dataclass(frozen=True)
class QueryResult:
    query_id: str
    query_type: str
    baseline: str
    recall_at_5: float
    recall_at_10: float
    mrr_at_10: float
    tokens_used: int
    evidence_validity: float
    distractor_rate: float
    latency_ms: float
    returned_paths: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            **self.__dict__,
            "returned_paths": list(self.returned_paths),
        }


def evaluate_query(
    query: GoldQuery,
    baseline: str,
    spans: list[ReturnedSpan],
    tokens_used: int,
    latency_ms: float,
    root: Path,
) -> QueryResult:
    return QueryResult(
        query_id=query.id,
        query_type=query.type,
        baseline=baseline,
        recall_at_5=recall_at_k(spans, query.required_spans, 5),
        recall_at_10=recall_at_k(spans, query.required_spans, 10),
        mrr_at_10=mrr_at_k(spans, query.required_spans, 10),
        tokens_used=tokens_used,
        evidence_validity=evidence_validity(spans, root),
        distractor_rate=distractor_rate(spans, query.distractor_paths),
        latency_ms=round(latency_ms, 2),
        returned_paths=tuple(dict.fromkeys(s.path for s in spans)),
    )


def aggregate_results(results: list[QueryResult]) -> dict[str, object]:
    def summarize(items: list[QueryResult]) -> dict[str, object]:
        return {
            "n": len(items),
            "recall@5": round(sum(r.recall_at_5 for r in items) / len(items), 4) if items else 0.0,
            "recall@10": (
                round(sum(r.recall_at_10 for r in items) / len(items), 4) if items else 0.0
            ),
            "recall@10_ci95": bootstrap_ci([r.recall_at_10 for r in items]),
            "mrr@10": round(sum(r.mrr_at_10 for r in items) / len(items), 4) if items else 0.0,
            "tokens_used_mean": round(sum(r.tokens_used for r in items) / len(items), 1)
            if items
            else 0.0,
            "evidence_validity": round(sum(r.evidence_validity for r in items) / len(items), 4)
            if items
            else 0.0,
            "distractor_rate": round(sum(r.distractor_rate for r in items) / len(items), 4)
            if items
            else 0.0,
            "latency_ms_p50": _percentile([r.latency_ms for r in items], 50),
            "latency_ms_p95": _percentile([r.latency_ms for r in items], 95),
        }

    by_type: dict[str, dict[str, object]] = {}
    for qtype in sorted({r.query_type for r in results}):
        by_type[qtype] = summarize([r for r in results if r.query_type == qtype])
    return {"overall": summarize(results), "by_type": by_type}


def _percentile(values: list[float], pct: int) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int((pct / 100) * len(ordered)))
    return round(ordered[idx], 2)
