"""Diff-driven incremental index updates with bounded reverse-edge invalidation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repoevidence.config import DEFAULT_EXTENSIONS, index_path
from repoevidence.graph.catalog import Catalog, assign_symbol_ids, module_of
from repoevidence.graph.identity import repo_id_for_root
from repoevidence.graph.model import SymbolRecord
from repoevidence.graph.resolve import Resolver
from repoevidence.parse.discovery import read_discovered
from repoevidence.parse.languages.registry import adapter_for
from repoevidence.parse.syntactic import ParsedFile
from repoevidence.retrieval.dense import DEFAULT_MODEL, embed_chunks, model_dim
from repoevidence.store.index import IndexStore

MAX_INVALIDATION_ROUNDS = 6


@dataclass(frozen=True)
class IncrementalReport:
    root: str
    changed_files: int
    reprocessed_files: int
    symbols: int
    edges: int
    observations: int
    chunks: int
    full: bool = False


def _summary(db: IndexStore, root: Path, changed: int, reprocessed: int) -> IncrementalReport:
    return IncrementalReport(
        root=str(root),
        changed_files=changed,
        reprocessed_files=reprocessed,
        symbols=db.count_rows("symbols"),
        edges=db.count_rows("edges"),
        observations=db.count_rows("observations"),
        chunks=db.count_rows("chunks"),
    )


def update_index(
    root: Path,
    store: IndexStore | None = None,
    extensions: tuple[str, ...] = DEFAULT_EXTENSIONS,
    dense: bool = False,
    model: str = DEFAULT_MODEL,
    model_cache_dir: Path | None = None,
    offline: bool = False,
    semantic: bool = False,
    lsp_binary: str | Sequence[str] | None = None,
    cache_dir: Path | None = None,
) -> IncrementalReport:
    """Re-parse changed files and reverse-edge dependents, matching a full build."""
    root = root.resolve()
    owns_store = store is None
    db = store or IndexStore(index_path(root, cache_dir))
    db.open(create=True)
    provider: Any | None = None
    try:
        repo_id = db.get_meta("repo_id") or repo_id_for_root(str(root))
        db.set_meta("repo_id", repo_id)
        db.set_meta("extensions", ",".join(extensions))
        if dense:
            db.configure_dense(model, model_dim(model))
            if db.vec_count() < len(list(db.iter_chunks())):
                from repoevidence.graph.builder import build_index

                report = build_index(
                    root,
                    store=db,
                    extensions=extensions,
                    dense=True,
                    model=model,
                    model_cache_dir=model_cache_dir,
                    offline=offline,
                )
                return IncrementalReport(
                    root=report.root,
                    changed_files=report.files,
                    reprocessed_files=report.files,
                    symbols=report.symbols,
                    edges=report.edges,
                    observations=report.observations,
                    chunks=report.chunks,
                    full=False,
                )
        indexed = {f.path: f.sha256 for f in db.iter_files()}
        discovered = {
            item.source.path: (item.source, item.content)
            for item in read_discovered(root, extensions)
        }
        changed = {
            path
            for path in set(indexed) | set(discovered)
            if indexed.get(path) != (discovered[path][0].sha256 if path in discovered else None)
        }
        if not changed:
            return _summary(db, root, 0, 0)

        deletions = sorted(set(indexed) - set(discovered))
        parsed_cache: dict[str, ParsedFile] = {}

        def parse(path: str) -> ParsedFile:
            if path not in parsed_cache:
                adapter = adapter_for(path)
                if adapter is None:
                    raise ValueError(f"No language adapter for {path}")
                parsed_cache[path] = adapter.parse(discovered[path][1])
            return parsed_cache[path]

        def symbol_rows(path: str) -> tuple[SymbolRecord, ...]:
            return assign_symbol_ids(repo_id, path, parse(path), module_of(path))

        overrides: dict[str, tuple[SymbolRecord, ...]] = {
            path: symbol_rows(path) if path in discovered else () for path in changed
        }
        affected = set(changed)
        seen_dependents: set[str] = set()

        def symbol_signature(rows: Sequence[SymbolRecord]) -> tuple[object, ...]:
            return tuple(
                sorted(
                    (r.qualified_name, r.kind, r.start_line, r.end_line, r.signature_hash)
                    for r in rows
                )
            )

        # Only changes to declarations can invalidate other files' resolution;
        # comment/body-only edits require re-chunking of the edited file alone.
        symbol_changed = {
            path
            for path in affected
            if symbol_signature(db.symbols_of_path(path))
            != symbol_signature(overrides.get(path, ()))
        }

        for _ in range(MAX_INVALIDATION_ROUNDS):
            target_ids: set[str] = set()
            for path in sorted(symbol_changed):
                target_ids.update(s.id for s in db.symbols_of_path(path))
                target_ids.update(s.id for s in overrides.get(path, ()))
            deps = db.dependents_of(target_ids) | db.observation_dependents(
                sorted(symbol_changed), sorted(target_ids)
            )
            deps -= affected | set(deletions)
            if not deps or deps.issubset(seen_dependents):
                break
            seen_dependents.update(deps)
            affected.update(deps)
            symbol_changed.update(deps)
            for path in deps:
                if path in discovered:
                    overrides[path] = symbol_rows(path)

        catalog = Catalog.from_store_symbols(
            repo_id,
            db.iter_symbols(),
            overrides,
            parsed_cache,
        )
        semantic_target = None
        if semantic:
            from repoevidence.semantic.provider import LspProvider

            provider = LspProvider(root, binary=lsp_binary)
            if provider.start():
                semantic_target = provider.resolve_target
                db.set_meta("lsp_status", "lsp")
            else:
                provider.close()
                provider = None
                db.set_meta("lsp_status", "unavailable")
        resolver = Resolver(
            catalog, semantic_target=semantic_target, semantic_strict=semantic_target is not None
        )
        with db.transaction():
            for path in deletions:
                db.delete_file(path)
            for path in sorted(affected):
                if path in discovered:
                    source, _content = discovered[path]
                    db.replace_file(resolver.resolve_file(path, source, parse(path)))
            if dense:
                wanted = {p for p in affected if p in discovered}
                vec_rows = [(c.id, c.text) for c in db.iter_chunks() if c.file_path in wanted]
                db.insert_vec_chunks(
                    embed_chunks(
                        vec_rows,
                        model=model,
                        dim=db.vec_dim,
                        cache_dir=model_cache_dir,
                        offline=offline,
                    )
                )
            db.set_meta("updated_at", datetime.now(UTC).isoformat())
        return _summary(db, root, len(changed), len(affected))
    finally:
        if provider is not None:
            provider.close()
        if owns_store:
            db.close()
