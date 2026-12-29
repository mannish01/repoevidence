"""Repository-wide symbol catalog used for conservative resolution."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from repoevidence.graph.identity import symbol_id
from repoevidence.graph.model import SourceFile, SymbolKind, SymbolRecord
from repoevidence.parse.syntactic import ParsedFile


@dataclass(frozen=True)
class SymbolInfo:
    id: str
    file_path: str
    qualified_name: str
    kind: SymbolKind
    enclosing_class: str | None = None
    signature_hash: str = ""


SOURCE_EXT_RE = re.compile(r"\.(?:d\.[cm]?ts|[cm]?[jt]sx?|[cm]?ts|py|go|rs)$")


def module_of(path: str) -> str:
    """Convert a relative source file path to its dotted module name."""
    normalized = path.replace("\\", "/")
    if normalized.startswith("src/"):
        normalized = normalized[4:]
    is_python = normalized.endswith(".py")
    is_declaration = (
        normalized.endswith(".d.ts")
        or normalized.endswith(".d.mts")
        or normalized.endswith(".d.cts")
    )
    tag = ""
    if is_declaration:
        tag = ".d"
    elif normalized.endswith((".mjs", ".cjs", ".jsx", ".tsx")):
        tag = normalized[normalized.rfind(".") :]
    normalized = SOURCE_EXT_RE.sub("", normalized) + tag
    if is_python and normalized.endswith("/__init__"):
        normalized = normalized[: -len("/__init__")]
    elif not is_python and normalized.endswith("/index"):
        normalized = normalized[: -len("/index")]
    return normalized.replace("/", ".")


def assign_symbol_ids(
    repo_id: str,
    path: str,
    parsed: ParsedFile,
    module_qual: str,
) -> tuple[SymbolRecord, ...]:
    """Build symbol rows for one file with stable occurrence-indexed IDs."""
    seen: Counter[str] = Counter()
    declarations = sorted(parsed.declarations, key=lambda d: (d.start_byte, d.signature_hash))
    rows: list[SymbolRecord] = []
    for decl in declarations:
        full_name = f"{module_qual}.{decl.qualified_name}"
        idx = seen[decl.qualified_name]
        seen[decl.qualified_name] += 1
        rows.append(
            SymbolRecord(
                id=symbol_id(repo_id, full_name, idx),
                file_path=path,
                qualified_name=full_name,
                kind=decl.kind,
                start_line=decl.start_line,
                end_line=decl.end_line,
                start_byte=decl.start_byte,
                end_byte=decl.end_byte,
                node_path=decl.node_path,
                signature_hash=decl.signature_hash,
                provenance="syntactic",
            )
        )
    module_id = symbol_id(repo_id, module_qual, 0)
    rows.append(
        SymbolRecord(
            id=module_id,
            file_path=path,
            qualified_name=module_qual,
            kind="module",
            start_line=1,
            end_line=1,
            start_byte=0,
            end_byte=0,
            node_path="",
            signature_hash="",
            provenance="syntactic",
        )
    )
    return tuple(rows)


@dataclass
class Catalog:
    repo_id: str
    by_qualified: dict[str, tuple[SymbolInfo, ...]]
    by_id: dict[str, SymbolInfo]
    module_files: dict[str, str]
    file_modules: dict[str, str]
    file_symbols: dict[str, dict[str, SymbolInfo]]
    symbol_rows: dict[str, tuple[SymbolRecord, ...]]
    declarations: dict[str, ParsedFile]

    @classmethod
    def build(
        cls,
        repo_id: str,
        parsed_files: dict[str, tuple[SourceFile, ParsedFile]],
    ) -> Catalog:
        by_qualified: dict[str, list[SymbolInfo]] = defaultdict(list)
        by_id: dict[str, SymbolInfo] = {}
        module_files: dict[str, str] = {}
        file_modules: dict[str, str] = {}
        file_symbols: dict[str, dict[str, SymbolInfo]] = {}
        symbol_rows: dict[str, tuple[SymbolRecord, ...]] = {}

        for path, (_, parsed) in parsed_files.items():
            mod = module_of(path)
            file_modules[path] = mod
            module_files[mod] = path
            decl_info = {f"{mod}.{d.qualified_name}": d for d in parsed.declarations}
            rows = assign_symbol_ids(repo_id, path, parsed, mod)
            symbol_rows[path] = rows
            for row in rows:
                decl = decl_info.get(row.qualified_name)
                info = SymbolInfo(
                    id=row.id,
                    file_path=path,
                    qualified_name=row.qualified_name,
                    kind=row.kind,
                    enclosing_class=decl.enclosing_class if decl is not None else None,
                    signature_hash=row.signature_hash,
                )
                by_qualified[row.qualified_name].append(info)
                by_id[row.id] = info
                file_symbols.setdefault(path, {})[row.qualified_name] = info

        return cls(
            repo_id=repo_id,
            by_qualified={k: tuple(v) for k, v in by_qualified.items()},
            by_id=by_id,
            module_files=module_files,
            file_modules=file_modules,
            file_symbols=file_symbols,
            symbol_rows=symbol_rows,
            declarations={p: pair[1] for p, pair in parsed_files.items()},
        )

    @classmethod
    def from_store_symbols(
        cls,
        repo_id: str,
        symbol_rows: Iterable[SymbolRecord],
        overrides: Mapping[str, tuple[SymbolRecord, ...]] | None = None,
        declarations: Mapping[str, ParsedFile] | None = None,
    ) -> Catalog:
        """Rebuild a catalog from SQLite rows, substituting freshly parsed paths."""
        grouped: dict[str, list[SymbolRecord]] = defaultdict(list)
        for row in symbol_rows:
            if overrides is not None and row.file_path in overrides:
                continue
            grouped[row.file_path].append(row)
        for override_path, override_rows in (overrides or {}).items():
            grouped[override_path] = list(override_rows)

        by_qualified: dict[str, list[SymbolInfo]] = defaultdict(list)
        by_id: dict[str, SymbolInfo] = {}
        module_files: dict[str, str] = {}
        file_modules: dict[str, str] = {}
        file_symbols: dict[str, dict[str, SymbolInfo]] = {}
        final_rows: dict[str, tuple[SymbolRecord, ...]] = {}
        decls = declarations or {}

        for path, rows in grouped.items():
            if not rows:
                continue
            rows.sort(key=lambda r: (r.start_line, r.qualified_name))
            final_rows[path] = tuple(rows)
            module_symbol = next((r for r in rows if r.kind == "module"), None)
            mod = module_symbol.qualified_name if module_symbol else module_of(path)
            file_modules[path] = mod
            module_files[mod] = path
            parsed = decls.get(path)
            decl_map = (
                {f"{mod}.{d.qualified_name}": d for d in parsed.declarations}
                if parsed is not None
                else {}
            )
            bucket: dict[str, SymbolInfo] = {}
            for row in rows:
                decl = decl_map.get(row.qualified_name)
                info = SymbolInfo(
                    id=row.id,
                    file_path=path,
                    qualified_name=row.qualified_name,
                    kind=row.kind,
                    enclosing_class=decl.enclosing_class if decl is not None else None,
                    signature_hash=row.signature_hash,
                )
                by_qualified[row.qualified_name].append(info)
                by_id[row.id] = info
                bucket[row.qualified_name] = info
            file_symbols[path] = bucket

        return cls(
            repo_id=repo_id,
            by_qualified={k: tuple(v) for k, v in by_qualified.items()},
            by_id=by_id,
            module_files=module_files,
            file_modules=file_modules,
            file_symbols=file_symbols,
            symbol_rows=final_rows,
            declarations=dict(decls),
        )

    def symbols_named(self, qualified_name: str) -> tuple[SymbolInfo, ...]:
        return self.by_qualified.get(qualified_name, ())

    def module_symbol(self, path: str) -> SymbolInfo | None:
        mod = self.file_modules.get(path)
        if mod is None:
            return None
        candidates = self.by_qualified.get(mod, ())
        return next((s for s in candidates if s.file_path == path and s.kind == "module"), None)
