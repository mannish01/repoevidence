from __future__ import annotations

import hashlib
from pathlib import Path

from repoevidence.bench.gold import GoldQuery, SpanRef
from repoevidence.bench.metrics import (
    ReturnedSpan,
    aggregate_results,
    bootstrap_ci,
    distractor_rate,
    evaluate_query,
    evidence_validity,
    mrr_at_k,
    overlap_ratio,
    recall_at_k,
)


def _span(path: str, start: int, end: int, score: float = 1.0) -> ReturnedSpan:
    return ReturnedSpan(path, start, end, "0" * 64, score, "test")


def test_overlap_and_recall() -> None:
    required = (SpanRef("a.py", 10, 19), SpanRef("b.py", 1, 5))
    boundary = [_span("a.py", 15, 24)]
    assert overlap_ratio(boundary[0], required[0]) == 0.5
    assert recall_at_k(boundary, required, 1) == 0.5
    returned = [_span("c.py", 1, 5), _span("a.py", 10, 19), _span("b.py", 1, 5)]
    assert recall_at_k(returned, required, 1) == 0.0
    assert recall_at_k(returned, required, 3) == 1.0
    assert mrr_at_k(returned, required, 3) == 0.5


def test_evidence_validity_and_distractors(tmp_path: Path) -> None:
    target = tmp_path / "a.py"
    target.write_text("x = 1\n", encoding="utf-8")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    spans = [_span("a.py", 1, 1), _span("a.py", 1, 1)]
    assert evidence_validity([], tmp_path) == 1.0
    assert evidence_validity([ReturnedSpan("a.py", 1, 1, digest, 1.0, "test")], tmp_path) == 1.0
    assert evidence_validity(spans, tmp_path) == 0.0
    assert distractor_rate(spans, ("a.py",)) == 1.0
    assert distractor_rate(spans, ()) == 0.0


def test_bootstrap_ci_is_deterministic() -> None:
    values = [0.0, 0.5, 1.0, 1.0]
    assert bootstrap_ci(values, iterations=200) == bootstrap_ci(values, iterations=200)
    lo, hi = bootstrap_ci(values, iterations=200)
    assert lo <= hi


def test_evaluate_query_and_aggregate(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n" * 10, encoding="utf-8")
    digest = hashlib.sha256((tmp_path / "a.py").read_bytes()).hexdigest()
    query = GoldQuery("q1", "fx", "needle", "exact_symbol", (SpanRef("a.py", 1, 5),), (), ())
    spans = [ReturnedSpan("a.py", 1, 5, digest, 2.0, "bm25")]
    result = evaluate_query(query, "bm25_only", spans, 42, 1.5, tmp_path)
    assert result.recall_at_10 == 1.0
    assert result.tokens_used == 42
    assert result.evidence_validity == 1.0

    agg = aggregate_results([result])
    overall = agg["overall"]
    assert isinstance(overall, dict)
    assert overall["recall@10"] == 1.0
    assert overall["n"] == 1
