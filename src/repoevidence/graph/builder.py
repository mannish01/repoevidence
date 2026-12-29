"""Two-pass repository indexing: parse catalog, then resolve and write atomically."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from repoevidence.config import DEFAULT_EXTENSIONS, index_path
from repoevidence.graph.catalog import Catalog
from repoevidence.graph.identity import repo_id_for_root
from repoevidence.graph.model import SourceFile
from repoevidence.graph.resolve import Resolver
from repoevidence.parse.discovery import read_discovered
from repoevidence.parse.languages.registry import adapter_for
from repoevidence.parse.syntactic import ParsedFile
from repoevidence.retrieval.dense import DEFAULT_MODEL, embed_chunks, enrich_chunk_text, model_dim
from repoevidence.store.index import IndexStore


@dataclass(frozen=True)
class IndexReport:
    root: str
    files: int
    symbols: int
    edges: int
    observations: int
    chunks: int
    full: bool


def build_index(
    root: Path,
    store: IndexStore | None = None,
    extensions: tuple[str, ...] = DEFAULT_EXTENSIONS,
    changed_paths: set[str] | None = None,
    dense: bool = False,
    model: str = DEFAULT_MODEL,
    model_cache_dir: Path | None = None,
    offline: bool = False,
    semantic: bool = False,
    lsp_binary: str | Sequence[str] | None = None,
) -> IndexReport:
    root = root.resolve()
    owns_store = store is None
    db = store or IndexStore(index_path(root))
    db.open(create=True)
    provider: Any | None = None
    try:
        if dense:
            db.configure_dense(model, model_dim(model))
        repo_id = repo_id_for_root(str(root))
        db.set_meta("repo_id", repo_id)
        db.set_meta("extensions", ",".join(extensions))
        parsed_files: dict[str, tuple[SourceFile, ParsedFile]] = {}
        for item in read_discovered(root, extensions):
            adapter = adapter_for(item.source.path)
            if adapter is not None:
                parsed_files[item.source.path] = (item.source, adapter.parse(item.content))
        catalog = Catalog.build(repo_id, parsed_files)
        lsp_status = "syntactic"
        semantic_target = None
        if semantic:
            from repoevidence.semantic.provider import LspProvider

            provider = LspProvider(root, binary=lsp_binary)
            if provider.start():
                semantic_target = provider.resolve_target
                lsp_status = "lsp"
            else:
                provider.close()
                provider = None
        db.set_meta("lsp_status", lsp_status)
        resolver = Resolver(
            catalog, semantic_target=semantic_target, semantic_strict=semantic_target is not None
        )
        if changed_paths is None:
            db.clear_all()

        targets = sorted(changed_paths) if changed_paths is not None else sorted(parsed_files)
        for path in targets:
            if path in parsed_files:
                source, parsed = parsed_files[path]
                db.replace_file(resolver.resolve_file(path, source, parsed))
            else:
                db.delete_file(path)

        # Prune rows for files that vanished from the working tree.
        for indexed in [f.path for f in db.iter_files()]:
            if indexed not in parsed_files:
                db.delete_file(indexed)

        if dense:
            wanted = set(targets if changed_paths is not None else parsed_files)
            symbol_starts: dict[str, list[tuple[int, str]]] = {}
            for sym in db.iter_symbols():
                if sym.file_path in wanted and sym.kind != "module":
                    symbol_starts.setdefault(sym.file_path, []).append(
                        (sym.start_line, sym.qualified_name)
                    )
            vec_rows = []
            for c in db.iter_chunks():
                if c.file_path not in wanted:
                    continue
                names = [
                    name
                    for line, name in symbol_starts.get(c.file_path, ())
                    if c.start_line <= line <= c.end_line
                ][:8]
                vec_rows.append((c.id, enrich_chunk_text(c.file_path, c.text, names)))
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
        return IndexReport(
            root=str(root),
            files=len(parsed_files),
            symbols=len(list(db.iter_symbols())),
            edges=len(list(db.iter_edges())),
            observations=len(list(db.iter_observations())),
            chunks=len(list(db.iter_chunks())),
            full=changed_paths is None,
        )
    finally:
        if provider is not None:
            provider.close()
        if owns_store:
            db.close()
