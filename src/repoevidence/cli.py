"""Command-line entry point for RepoEvidence."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click

from repoevidence import __version__
from repoevidence.bench.fixtures import FixtureError, load_manifests
from repoevidence.bench.gold import GoldError
from repoevidence.bench.harness import (
    HarnessError,
    run_suite,
    summarize_console,
    validate_all_gold,
)
from repoevidence.bench.harness import fetch_fixtures as fetch_fixtures_cmd
from repoevidence.config import DEFAULT_BUDGET, index_path
from repoevidence.graph.builder import build_index
from repoevidence.graph.incremental import update_index
from repoevidence.impact import analyze_diff
from repoevidence.mcp_server import RepoEvidenceMCP
from repoevidence.retrieval.assemble import assemble_context
from repoevidence.retrieval.dense import (
    DEFAULT_MODEL,
    DenseError,
    default_cache_dir,
    fetch_model,
    model_is_cached,
)
from repoevidence.retrieval.rerank import (
    DEFAULT_RERANK_MODEL,
    fetch_reranker,
    rerank_is_cached,
)
from repoevidence.retrieval.tokenizer import TokenizerUnavailable
from repoevidence.store.freshness import check_freshness
from repoevidence.store.index import IndexStore, StoreError
from repoevidence.watch import watch_and_index

DEFAULT_BENCHMARKS_DIR = Path(__file__).resolve().parents[2] / "benchmarks"


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="repoe")
@click.option(
    "--cache-dir",
    type=click.Path(path_type=Path),
    default=None,
    help="Override the default .repoevidence index directory.",
)
@click.pass_context
def main(ctx: click.Context, cache_dir: Path | None) -> None:
    """Local-first, evidence-backed repository intelligence."""
    ctx.ensure_object(dict)
    ctx.obj["cache_dir"] = cache_dir


def _cache_dir(ctx: click.Context) -> Path | None:
    obj = ctx.obj if isinstance(ctx.obj, dict) else {}
    return obj.get("cache_dir")


def _open(root: Path, create: bool = False, cache_dir: Path | None = None) -> IndexStore:
    store = IndexStore(index_path(root, cache_dir))
    try:
        store.open(create=create)
    except StoreError as exc:
        raise click.ClickException(str(exc)) from exc
    return store


@main.command("index")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--full", is_flag=True, help="Force a full rebuild instead of an incremental update.")
@click.option("--dense", is_flag=True, help="Compute and store local ONNX embeddings.")
@click.option("--offline", is_flag=True, help="Never download model weights.")
@click.option("--model", default=DEFAULT_MODEL, show_default=True)
@click.option("--model-cache-dir", type=click.Path(path_type=Path), default=None)
@click.option("--semantic", is_flag=True, help="Opt in to LSP type-aware resolution (Python).")
def index_cmd(
    ctx: click.Context,
    path: Path,
    full: bool,
    dense: bool,
    offline: bool,
    model: str,
    model_cache_dir: Path | None,
    semantic: bool,
) -> None:
    """Build or update the local .repoevidence/index.sqlite index."""
    kwargs: dict[str, Any] = {
        "dense": dense,
        "model": model,
        "model_cache_dir": model_cache_dir,
        "offline": offline,
        "semantic": semantic,
    }
    cache_dir = _cache_dir(ctx)
    db_path = index_path(path, cache_dir)
    try:
        if full or not db_path.is_file():
            store = IndexStore(db_path)
            report = build_index(path, store=store, **kwargs)
            mode = "Full"
            click.echo(
                f"{mode} index: {report.files} files · {report.symbols} symbols · "
                f"{report.edges} edges · {report.observations} observations · "
                f"{report.chunks} chunks"
            )
        else:
            store = IndexStore(db_path)
            inc = update_index(path, store=store, **kwargs)
            mode = "Incremental" if inc.changed_files else "Unchanged"
            click.echo(
                f"{mode}: {inc.changed_files} changed · {inc.reprocessed_files} reprocessed · "
                f"{inc.symbols} symbols · {inc.edges} edges"
            )
        click.echo(f"Index: {db_path}")
    except (DenseError, FixtureError, StoreError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("query")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.argument("question")
@click.option("--budget", type=int, default=DEFAULT_BUDGET, show_default=True)
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text")
@click.option(
    "--profile",
    type=click.Choice(["auto", "bm25_graph", "dense_only", "hybrid"]),
    default="auto",
    show_default=True,
)
@click.option("--offline", is_flag=True, help="Never download model weights.")
@click.option("--rerank", is_flag=True, help="Apply the local cross-encoder reranker.")
def query_cmd(
    ctx: click.Context,
    path: Path,
    question: str,
    budget: int,
    fmt: str,
    profile: str,
    offline: bool,
    rerank: bool,
) -> None:
    """Retrieve ranked, fresh, token-budgeted evidence with source hashes."""
    store = _open(path, cache_dir=_cache_dir(ctx))
    try:
        result = assemble_context(
            store,
            path,
            question,
            budget=budget,
            profile=profile,
            offline=offline,
            rerank=rerank,
        )
    except (DenseError, TokenizerUnavailable) as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        store.close()
    if fmt == "json":
        click.echo(json.dumps(result.to_dict(), indent=2))
        return
    if result.stale:
        click.echo(
            f"Warning: index is {result.index_status}; stale evidence was excluded.", err=True
        )
    click.echo(f"# Context for: {question}")
    click.echo(
        f"{len(result.spans)} span(s), {result.tokens_used} exact tokens of {budget} "
        f"(index: {result.index_status})"
    )
    for span in result.spans:
        click.echo(f"\n## {span.path}:{span.start_line}-{span.end_line}")
        click.echo(f"score={span.score} reason={span.reason} sha256={span.sha256[:12]}\n")
        click.echo(span.snippet)


@main.command("symbols")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--name", default="", help="Substring to match in qualified names.")
@click.option("--kind", type=click.Choice(["module", "class", "function", "method"]))
@click.option("--limit", type=int, default=100, show_default=True)
def symbols_cmd(ctx: click.Context, path: Path, name: str, kind: str | None, limit: int) -> None:
    """List indexed symbols."""
    store = _open(path, cache_dir=_cache_dir(ctx))
    try:
        rows = store.find_symbols(name=name or None, kind=kind, limit=limit)  # type: ignore[arg-type]
    finally:
        store.close()
    for s in rows:
        click.echo(f"{s.qualified_name} [{s.kind}] {s.file_path}:{s.start_line}-{s.end_line}")
    click.echo(f"{len(rows)} symbol(s)")


@main.command("status")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--json", "as_json", is_flag=True)
@click.option("--strict", is_flag=True, help="Exit 3 when the index is not FRESH.")
@click.option("--lsp", "show_lsp", is_flag=True, help="Include opt-in LSP availability.")
def status_cmd(ctx: click.Context, path: Path, as_json: bool, strict: bool, show_lsp: bool) -> None:
    """Report index freshness against on-disk source files."""
    store = _open(path, cache_dir=_cache_dir(ctx))
    try:
        report = check_freshness(store, str(path))
        data: dict[str, Any] = {
            "state": report.state,
            "files": len(list(store.iter_files())),
            "symbols": len(list(store.iter_symbols())),
            "edges": len(list(store.iter_edges())),
            "stale_files": list(report.stale_files),
            "missing_files": list(report.missing_files),
            "new_files": list(report.new_files),
            "vec_chunks": store.vec_count(),
            "embedding_model": store.get_meta("embedding_model"),
        }
        if show_lsp:
            from repoevidence.semantic.provider import LspProvider

            data["lsp_status"] = LspProvider(path).status()
    finally:
        store.close()
    if as_json:
        click.echo(json.dumps(data, indent=2))
    else:
        click.echo(f"State: {report.state} · {data['files']} files · {data['symbols']} symbols")
        if show_lsp:
            click.echo(f"LSP: {data['lsp_status']}")
        for label, items in (
            ("Stale", report.stale_files),
            ("Missing", report.missing_files),
            ("New", report.new_files),
        ):
            for item in items:
                click.echo(f"  {label}: {item}")
    if strict and not report.ok:
        raise SystemExit(3)


@main.command("impact")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option(
    "--diff",
    "diff_path",
    required=True,
    type=click.Path(path_type=Path),
    help="Unified diff file, or '-' to read stdin.",
)
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text")
def impact_cmd(ctx: click.Context, path: Path, diff_path: Path, fmt: str) -> None:
    """Report evidence-backed reverse dependencies affected by a unified diff."""
    diff_text = (
        sys.stdin.read()
        if str(diff_path) == "-"
        else diff_path.read_text(encoding="utf-8", errors="replace")
    )
    store = _open(path, cache_dir=_cache_dir(ctx))
    try:
        result = analyze_diff(store, str(path), diff_text)
    finally:
        store.close()
    if fmt == "json":
        click.echo(json.dumps(result.to_dict(), indent=2))
        return
    if result.index_status != "FRESH":
        click.echo(f"Warning: index is {result.index_status}; stale evidence excluded.", err=True)
    click.echo(f"Changed files: {', '.join(result.changed_files) or '(none)'}")
    for item in result.affected:
        mark = " [test]" if item.is_test else ""
        click.echo(
            f"  d{item.depth}{mark} {item.symbol} — {item.path}:{item.start_line}-{item.end_line} "
            f"({item.reason}, {item.provenance}, sha256={item.sha256[:12]})"
        )
    for item in result.uncertain:
        click.echo(
            f"  uncertain {item.symbol} — {item.path}:{item.start_line} "
            f"({item.reason}; not a confirmed edge)"
        )
    if not result.affected and not result.uncertain:
        click.echo("  no affected symbols found")


@main.command("review")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option(
    "--diff",
    "diff_path",
    required=True,
    type=click.Path(path_type=Path),
    help="Unified diff file, or '-' to read stdin.",
)
@click.option("--format", "fmt", type=click.Choice(["text", "json"]), default="text")
def review_cmd(ctx: click.Context, path: Path, diff_path: Path, fmt: str) -> None:
    """Read-only, evidence-backed review summary for a unified diff."""
    diff_text = (
        sys.stdin.read()
        if str(diff_path) == "-"
        else diff_path.read_text(encoding="utf-8", errors="replace")
    )
    store = _open(path, cache_dir=_cache_dir(ctx))
    try:
        report = analyze_diff(store, str(path), diff_text)
    finally:
        store.close()
    tests = [i for i in report.affected if i.is_test]
    direct = [i for i in report.affected if i.depth == 1]
    summary: dict[str, Any] = {
        "index_status": report.index_status,
        "changed_files": list(report.changed_files),
        "direct_callers": len(direct),
        "affected_tests": len(tests),
        "uncertain_observations": len(report.uncertain),
        "evidence": [i.to_dict() for i in report.affected],
        "uncertain": [i.to_dict() for i in report.uncertain],
    }
    if fmt == "json":
        click.echo(json.dumps(summary, indent=2))
        return
    click.echo(f"Review: {len(report.changed_files)} changed file(s) · index {report.index_status}")
    click.echo(
        f"  {summary['direct_callers']} direct caller(s) · {summary['affected_tests']} "
        f"affected test(s) · {summary['uncertain_observations']} uncertain observation(s)"
    )
    for item in report.affected[:20]:
        click.echo(
            f"  d{item.depth} {item.symbol} — {item.path}:{item.start_line}-{item.end_line} "
            f"({item.reason}, sha256={item.sha256[:12]})"
        )
    if report.index_status != "FRESH":
        click.echo("Warning: stale evidence excluded; re-run `repoe index`.", err=True)


@main.command("export-graph")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("-o", "--output", type=click.Path(path_type=Path), required=True)
@click.option("--max-nodes", type=int, default=300, show_default=True)
def export_graph_cmd(ctx: click.Context, path: Path, output: Path, max_nodes: int) -> None:
    """Export a single static offline HTML graph explorer from the local index."""
    from repoevidence.export.graph_html import export_graph_html

    store = _open(path, cache_dir=_cache_dir(ctx))
    try:
        written = export_graph_html(store, output, max_nodes=max_nodes)
    finally:
        store.close()
    click.echo(f"Wrote offline graph explorer: {written}")


@main.command("watch")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--debounce", type=int, default=300, show_default=True, help="Debounce in ms.")
def watch_cmd(ctx: click.Context, path: Path, debounce: int) -> None:
    """Watch source files and keep the local index fresh."""
    try:
        for cycle in watch_and_index(path, debounce_ms=debounce, cache_dir=_cache_dir(ctx)):
            if cycle.error is not None:
                click.echo(f"Update failed: {cycle.error}", err=True)
                continue
            assert cycle.report is not None
            click.echo(
                f"Updated: {cycle.report.changed_files} changed · "
                f"{cycle.report.reprocessed_files} reprocessed · {cycle.report.symbols} symbols"
            )
    except (FixtureError, StoreError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@main.group("model")
def model_group() -> None:
    """Manage local ONNX embedding weights."""


@model_group.command("fetch")
@click.option("--model", default=DEFAULT_MODEL, show_default=True)
@click.option("--model-cache-dir", type=click.Path(path_type=Path), default=None)
@click.option("--rerank", is_flag=True, help="Fetch the default cross-encoder reranker.")
def model_fetch_cmd(model: str, model_cache_dir: Path | None, rerank: bool) -> None:
    """Explicitly download embedding or reranker weights into the local cache."""
    try:
        if rerank:
            cache = fetch_reranker(cache_dir=model_cache_dir)
            name = DEFAULT_RERANK_MODEL
        else:
            cache = fetch_model(model=model, cache_dir=model_cache_dir)
            name = model
    except DenseError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Model {name} ready in {cache}")


@model_group.command("status")
@click.option("--model", default=DEFAULT_MODEL, show_default=True)
@click.option("--model-cache-dir", type=click.Path(path_type=Path), default=None)
@click.option("--rerank", is_flag=True, help="Check the cross-encoder reranker cache.")
def model_status_cmd(model: str, model_cache_dir: Path | None, rerank: bool) -> None:
    """Report whether model weights are cached locally."""
    cache = model_cache_dir or default_cache_dir()
    name = DEFAULT_RERANK_MODEL if rerank else model
    cached = rerank_is_cached(name, cache) if rerank else model_is_cached(name, cache)
    click.echo(f"{name}: {'cached' if cached else 'not downloaded'} ({cache})")


@main.command("mcp")
@click.pass_context
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
def mcp_cmd(ctx: click.Context, path: Path) -> None:
    """Run the read-only MCP server over stdio."""
    try:
        server = RepoEvidenceMCP(path, cache_dir=_cache_dir(ctx))
    except StoreError as exc:
        raise click.ClickException(str(exc)) from exc
    try:
        server.run()
    finally:
        server.close()


@main.command("bench")
@click.option("--suite", type=click.Choice(["smoke", "full"]), default="smoke", show_default=True)
@click.option("--fetch-fixtures", is_flag=True, help="Download and verify pinned fixture tarballs.")
@click.option(
    "--validate-gold", is_flag=True, help="Validate gold queries against extracted fixtures."
)
@click.option("--fixture", default=None, help="Restrict to a single fixture id.")
@click.option("--cache-dir", type=click.Path(path_type=Path), default=None)
@click.option("--json", "output", type=click.Path(path_type=Path), default=None)
@click.option("--no-dense", is_flag=True, help="Skip dense/rerank ablations (CI fast path).")
@click.option(
    "--incremental-ratio",
    type=click.Path(path_type=Path),
    default=None,
    help="Measure one-file incremental vs full wall time on an extracted fixture.",
)
@click.option(
    "--lsp-precision",
    type=click.Path(path_type=Path),
    default=None,
    help="Measure syntactic call-edge precision vs a local LSP for an indexed repo.",
)
@click.option("--benchmarks-dir", type=click.Path(path_type=Path), default=None, hidden=True)
def bench_cmd(
    suite: str,
    fetch_fixtures: bool,
    validate_gold: bool,
    fixture: str | None,
    cache_dir: Path | None,
    output: Path | None,
    no_dense: bool,
    lsp_precision: Path | None,
    incremental_ratio: Path | None,
    benchmarks_dir: Path | None,
) -> None:
    """Run the reproducible benchmark harness."""
    root = benchmarks_dir or DEFAULT_BENCHMARKS_DIR
    if not root.is_dir():
        raise click.ClickException(
            f"Benchmark data directory not found: {root}. Run from a source checkout "
            "or pass --benchmarks-dir."
        )
    cache = cache_dir or Path.home() / ".cache" / "repoevidence" / "fixtures"

    if incremental_ratio is not None:
        from repoevidence.bench.incremental import measure_incremental_ratio

        manifests = load_manifests(root)
        match = next((m for m in manifests if not fixture or m.id == fixture), None)
        if match is None:
            raise click.ClickException(f"No matching fixture: {fixture}")
        measured = measure_incremental_ratio(incremental_ratio, match.extensions)
        click.echo(json.dumps(measured, indent=2))
        return

    if lsp_precision is not None:
        from repoevidence.bench.lsp_precision import measure_resolved_edge_precision

        try:
            measured = measure_resolved_edge_precision(lsp_precision)
        except (StoreError, OSError) as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(json.dumps(measured, indent=2))
        return

    try:
        if fetch_fixtures:
            paths = fetch_fixtures_cmd(root, cache, fixture)
            click.echo(f"Verified {len(paths)} fixture(s) in {cache}")
        if validate_gold:
            errors = validate_all_gold(root, cache, fixture)
            if errors:
                raise click.ClickException("Gold validation failed:\n" + "\n".join(errors[:20]))
            click.echo("Gold queries valid.")
        if not fetch_fixtures and not validate_gold:
            report = run_suite(
                root,
                suite=suite,
                cache_dir=cache,
                fixture_id=fixture,
                output=output,
                include_dense=not no_dense,
            )
            click.echo(summarize_console(report))
            if output is not None:
                click.echo(f"Wrote {output}")
    except (FixtureError, GoldError, HarnessError, TokenizerUnavailable) as exc:
        raise click.ClickException(str(exc)) from exc


if __name__ == "__main__":
    main()
