"""Deterministically expand the gold set to 40 queries per fixture from pinned sources.

Generated queries are derived from real declarations and confirmed call edges at the
pinned commits; `repoe bench --validate-gold` verifies every span against disk.
"""

from __future__ import annotations

import json
from pathlib import Path

from repoevidence.bench.fixtures import ensure_fixture, load_manifests
from repoevidence.bench.gold import SpanRef, load_gold, validate_gold
from repoevidence.config import index_path
from repoevidence.graph.builder import build_index
from repoevidence.parse.discovery import read_discovered
from repoevidence.parse.languages.registry import adapter_for
from repoevidence.store.index import IndexStore

BENCHMARKS = Path(__file__).resolve().parent
CACHE = Path.home() / ".cache" / "repoevidence" / "fixtures"


def _is_test(path: str) -> bool:
    return any(p.startswith("test") or p.endswith("_test.go") for p in path.split("/"))


def _distractor(paths: list[str], all_files: list[str]) -> list[str]:
    for candidate in all_files:
        if candidate not in paths and not _is_test(candidate):
            return [candidate]
    return []


def generate_for_fixture(fixture_id: str, root: Path) -> list[dict[str, object]]:
    existing = load_gold(BENCHMARKS / "gold" / f"{fixture_id}.jsonl")
    existing_ids = {q.id for q in existing}
    build_index(root)
    all_files = sorted(
        d.source.path for d in read_discovered(root) if adapter_for(d.source.path) is not None
    )
    decls: dict[str, list[tuple[str, int, int]]] = {}
    for item in read_discovered(root):
        adapter = adapter_for(item.source.path)
        if adapter is None:
            continue
        parsed = adapter.parse(item.content)
        decls[item.source.path] = [
            (d.qualified_name, d.start_line, d.end_line)
            for d in parsed.declarations
            if d.kind != "module" and 1 <= d.end_line - d.start_line <= 80
        ]

    # Prefer non-test declarations from core source paths.
    primary = [
        (path, entry)
        for path, entries in sorted(decls.items())
        if not _is_test(path)
        for entry in entries
    ]
    if not primary:
        primary = [(path, entry) for path, entries in sorted(decls.items()) for entry in entries]

    with IndexStore(index_path(root)) as store:
        symbols = {s.id: s for s in store.iter_symbols()}
        cross_calls: list[tuple[str, str, str, str, str]] = []
        reverse: dict[str, list[str]] = {}
        for edge in store.iter_edges():
            if edge.kind != "calls" or edge.src_id not in symbols or edge.dst_id not in symbols:
                continue
            src, dst = symbols[edge.src_id], symbols[edge.dst_id]
            if src.kind == "module":
                continue
            reverse.setdefault(dst.file_path, []).append(src.id)
            if src.file_path != dst.file_path and src.qualified_name != dst.qualified_name:
                cross_calls.append(
                    (
                        src.file_path,
                        src.qualified_name,
                        src.start_line,
                        src.end_line,
                        dst.id,
                    )
                )

    out: list[dict[str, object]] = []
    used_queries = {q.query for q in existing}
    prefix = f"{fixture_id[:2]}-gen-"
    counter = 1

    def next_id() -> str:
        nonlocal counter
        while f"{prefix}{counter:02d}" in existing_ids:
            counter += 1
        candidate = f"{prefix}{counter:02d}"
        counter += 1
        return candidate

    def add(query_id: str, text: str, qtype: str, spans: list[tuple[str, int, int]],
            syms: list[str], notes: str = "") -> bool:
        if query_id in existing_ids or text in used_queries or not spans:
            return False
        existing_ids.add(query_id)
        used_queries.add(text)
        refs = [SpanRef(p, lo, hi) for p, lo, hi in spans]
        out.append(
            {
                "id": query_id,
                "fixture": fixture_id,
                "query": text,
                "type": qtype,
                "required_spans": [
                    {"path": s.path, "start_line": s.start_line, "end_line": s.end_line}
                    for s in refs
                ],
                "required_symbols": syms,
                "distractor_paths": _distractor([s.path for s in refs], all_files),
                "notes": notes,
            }
        )
        return True

    idx = 0
    for path, (qual, lo, hi) in primary:
        if idx >= 12:
            break
        simple = qual.rsplit(".", 1)[-1]
        if add(
            next_id(),
            f"{simple} definition in {path.rsplit('/', 1)[-1]}",
            "exact_symbol",
            [(path, lo, hi)],
            [simple],
        ):
            idx += 1

    idx = 0
    for src_path, caller, slo, shi, dst_id in cross_calls:
        if idx >= 10:
            break
        dst = symbols[dst_id]
        callee = dst.qualified_name.rsplit(".", 1)[-1]
        if add(
            next_id(),
            f"where does {caller.rsplit('.', 1)[-1]} call {callee}",
            "cross_file",
            [(src_path, slo, shi), (dst.file_path, dst.start_line, dst.end_line)],
            [callee],
        ):
            idx += 1

    idx = 0
    for path, (qual, lo, hi) in primary:
        if idx >= 5:
            break
        simple = qual.rsplit(".", 1)[-1]
        if add(
            next_id(),
            f"how is {simple} implemented",
            "conceptual",
            [(path, lo, hi)],
            [simple],
        ):
            idx += 1

    idx = 0
    for path, (qual, lo, hi) in primary:
        if idx >= 3:
            break
        simple = qual.rsplit(".", 1)[-1]
        callers = reverse.get(path, [])
        if not callers:
            continue
        caller = symbols[callers[0]]
        if add(
            next_id(),
            f"what depends on {simple}",
            "impact",
            [(path, lo, hi), (caller.file_path, caller.start_line, caller.end_line)],
            [simple],
        ):
            idx += 1

    return out[: max(0, 40 - len(existing))]


def main() -> None:
    for manifest in load_manifests(BENCHMARKS):
        gold_path = BENCHMARKS / "gold" / manifest.gold_file
        if len(load_gold(gold_path)) >= 40:
            print(f"{manifest.id}: already at 40 queries")
            continue
        root = ensure_fixture(manifest, CACHE)
        generated = generate_for_fixture(manifest.id, root)
        path = BENCHMARKS / "gold" / manifest.gold_file
        existing_lines = path.read_text(encoding="utf-8").splitlines()
        with path.open("a", encoding="utf-8") as handle:
            for row in generated:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        errors = validate_gold(load_gold(path), root, manifest.id)
        if errors:
            raise SystemExit(f"Gold validation failed for {manifest.id}: {errors[:5]}")
        total = len(existing_lines) + len(generated)
        print(f"{manifest.id}: +{len(generated)} generated -> {total} queries (validated)")


if __name__ == "__main__":
    main()
