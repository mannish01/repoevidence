"""Orchestrate benchmark suites and emit reproducible JSON results."""

from __future__ import annotations

import json
import platform
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repoevidence import __version__
from repoevidence.bench.ablations import (
    AblationEngine,
    DenseOnlyEngine,
    HybridRerankEngine,
    HybridRrfEngine,
)
from repoevidence.bench.baselines import BM25Baseline, LexicalGraphBaseline
from repoevidence.bench.fixtures import ensure_fixture, load_manifests
from repoevidence.bench.gold import GoldError, GoldQuery, load_gold, validate_gold
from repoevidence.bench.metrics import QueryResult, aggregate_results, evaluate_query
from repoevidence.bench.slice1 import Slice1Engine

EngineFactory = Callable[[Path, tuple[str, ...]], BM25Baseline | Slice1Engine | AblationEngine]

BASELINE_FACTORIES: dict[str, EngineFactory] = {
    "bm25_only": BM25Baseline,
    "lexical_graph": LexicalGraphBaseline,
    "slice1_py": Slice1Engine,
    "dense_only": DenseOnlyEngine,
    "hybrid_rrf": HybridRrfEngine,
    "hybrid_rerank": HybridRerankEngine,
}


def _supports(factory: EngineFactory, extensions: tuple[str, ...]) -> bool:
    supports = getattr(factory, "supports", None)
    return supports(extensions) if callable(supports) else True


class HarnessError(Exception):
    """Raised when the benchmark cannot run."""


def _default_cache_dir(benchmarks_dir: Path) -> Path:
    return Path.home() / ".cache" / "repoevidence" / "fixtures"


def fetch_fixtures(
    benchmarks_dir: Path, cache_dir: Path, fixture_id: str | None = None
) -> list[Path]:
    roots: list[Path] = []
    for manifest in load_manifests(benchmarks_dir):
        if fixture_id and manifest.id != fixture_id:
            continue
        roots.append(ensure_fixture(manifest, cache_dir))
    return roots


def validate_all_gold(
    benchmarks_dir: Path, cache_dir: Path, fixture_id: str | None = None
) -> list[str]:
    errors: list[str] = []
    for manifest in load_manifests(benchmarks_dir):
        if fixture_id and manifest.id != fixture_id:
            continue
        root = ensure_fixture(manifest, cache_dir)
        path = benchmarks_dir / "gold" / manifest.gold_file
        if not path.is_file():
            errors.append(f"missing gold file: {path}")
            continue
        try:
            queries = load_gold(path)
        except GoldError as exc:
            errors.append(str(exc))
            continue
        errors.extend(validate_gold(queries, root, manifest.id))
    return errors


def _select_queries(queries: list[GoldQuery], suite: str) -> list[GoldQuery]:
    if suite == "smoke":
        return queries[:10]
    return queries


def run_suite(
    benchmarks_dir: Path,
    suite: str = "smoke",
    cache_dir: Path | None = None,
    fixture_id: str | None = None,
    output: Path | None = None,
    include_dense: bool = True,
) -> dict[str, object]:
    if suite not in {"smoke", "full"}:
        raise HarnessError(f"Unknown suite: {suite}")
    cache = cache_dir or _default_cache_dir(benchmarks_dir)
    manifests = [m for m in load_manifests(benchmarks_dir) if not fixture_id or m.id == fixture_id]
    if not manifests:
        raise HarnessError(f"No matching fixture: {fixture_id}")

    started = time.perf_counter()
    results: list[QueryResult] = []
    fixture_meta: list[dict[str, str]] = []
    active_baselines: set[str] = set()
    skipped: list[str] = []

    for manifest in manifests:
        root = ensure_fixture(manifest, cache)
        gold_path = benchmarks_dir / "gold" / manifest.gold_file
        if not gold_path.is_file():
            raise HarnessError(f"Missing gold file: {gold_path}")
        queries = _select_queries(load_gold(gold_path), suite)
        errors = validate_gold(queries, root, manifest.id)
        if errors:
            raise HarnessError("Gold validation failed: " + "; ".join(errors[:10]))
        fixture_meta.append(
            {
                "id": manifest.id,
                "repo": manifest.repo,
                "commit": manifest.commit,
                "sha256": manifest.sha256,
                "language": manifest.language,
                "license": manifest.license,
                "extracted_root": str(root),
            }
        )

        for baseline_name, factory in BASELINE_FACTORIES.items():
            if not _supports(factory, manifest.extensions):
                continue
            if not include_dense and getattr(factory, "requires_dense", False):
                continue
            smoke_only = getattr(factory, "smoke_only_fixture", None)
            if suite == "smoke" and smoke_only and manifest.id != smoke_only:
                continue
            if getattr(factory, "requires_dense", False):
                from repoevidence.config import index_path
                from repoevidence.store.index import IndexStore

                db_path = index_path(root)
                has_vectors = False
                if db_path.is_file():
                    probe = IndexStore(db_path)
                    probe.open(create=False)
                    has_vectors = probe.vec_count() > 0
                    probe.close()
                if not has_vectors:
                    skipped.append(f"{manifest.id}:{baseline_name} (dense index not built)")
                    continue
            active_baselines.add(baseline_name)
            baseline = factory(root, manifest.extensions)
            try:
                for query in queries:
                    t0 = time.perf_counter()
                    spans, tokens = baseline.retrieve(query.query)
                    elapsed_ms = (time.perf_counter() - t0) * 1000
                    results.append(
                        evaluate_query(query, baseline_name, spans, tokens, elapsed_ms, root)
                    )
            finally:
                baseline.close()

    by_baseline: dict[str, dict[str, object]] = {}
    for name in BASELINE_FACTORIES:
        if name not in active_baselines:
            continue
        subset = [r for r in results if r.baseline == name]
        by_baseline[name] = aggregate_results(subset)

    report: dict[str, object] = {
        "meta": {
            "generated_at": datetime.now(UTC).isoformat(),
            "tool_version": __version__,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "suite": suite,
            "query_count": len({r.query_id for r in results}),
            "baselines": [name for name in BASELINE_FACTORIES if name in active_baselines],
            "skipped_ablations": skipped,
            "elapsed_s": round(time.perf_counter() - started, 2),
            "note": (
                "CPU-only baseline and engine comparisons; exact tiktoken o200k_base counts. "
                "slice1_py applies to Python fixtures only."
            ),
        },
        "fixtures": fixture_meta,
        "aggregates": by_baseline,
        "per_query": [r.to_dict() for r in results],
    }
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def summarize_console(report: dict[str, Any]) -> str:
    lines = [
        f"Suite: {report['meta']['suite']} · queries: {report['meta']['query_count']} "
        f"· {report['meta']['elapsed_s']}s"
    ]
    for name, agg in report["aggregates"].items():
        overall = agg["overall"]
        lines.append(
            f"  {name:14s} recall@10={overall['recall@10']:.3f} "
            f"CI95={overall['recall@10_ci95']} mrr@10={overall['mrr@10']:.3f} "
            f"tokens={overall['tokens_used_mean']:.0f} validity={overall['evidence_validity']:.3f}"
        )
    return "\n".join(lines)


__all__ = [
    "BASELINE_FACTORIES",
    "HarnessError",
    "fetch_fixtures",
    "run_suite",
    "summarize_console",
    "validate_all_gold",
]
