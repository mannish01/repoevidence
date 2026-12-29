"""Conservative, provenance-tagged resolution of imports, calls and inheritance.

Edges are only emitted when exactly one in-repository target is proven. Every
other observation is recorded separately with a machine-readable reason.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from repoevidence.graph.catalog import Catalog, SymbolInfo, module_of
from repoevidence.graph.identity import symbol_id
from repoevidence.graph.model import (
    ChunkRecord,
    Edge,
    FileIndexData,
    Observation,
    SourceFile,
    SymbolRecord,
)
from repoevidence.parse.languages.python import PythonAdapter
from repoevidence.parse.syntactic import CallSite, ImportRef, ParsedFile
from repoevidence.retrieval.chunking import chunk_symbols
from repoevidence.retrieval.tokenizer import count_tokens

BUILTINS = frozenset(
    {
        "abs",
        "all",
        "any",
        "ascii",
        "bin",
        "bool",
        "bytes",
        "callable",
        "chr",
        "dict",
        "dir",
        "enumerate",
        "eval",
        "exec",
        "filter",
        "float",
        "format",
        "frozenset",
        "getattr",
        "globals",
        "hasattr",
        "hash",
        "hex",
        "id",
        "int",
        "isinstance",
        "issubclass",
        "iter",
        "len",
        "list",
        "locals",
        "map",
        "max",
        "min",
        "next",
        "object",
        "oct",
        "open",
        "ord",
        "pow",
        "print",
        "range",
        "repr",
        "reversed",
        "round",
        "set",
        "setattr",
        "slice",
        "sorted",
        "str",
        "sum",
        "super",
        "tuple",
        "type",
        "vars",
        "zip",
        "Exception",
        "BaseException",
        "ValueError",
        "TypeError",
        "KeyError",
        "AttributeError",
        "RuntimeError",
        "NotImplementedError",
        "OSError",
        "AssertionError",
        "StopIteration",
        "Protocol",
        "staticmethod",
        "classmethod",
        "property",
    }
)


@dataclass(frozen=True)
class Binding:
    kind: Literal["symbol", "module"]
    target_id: str
    target_qualified: str
    file_path: str | None = None


def _obs_id(path: str, line: int, start_byte: int, expression: str, state: str, reason: str) -> str:
    payload = f"{path}\0{line}\0{start_byte}\0{expression}\0{state}\0{reason}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


class Resolver:
    def __init__(
        self,
        catalog: Catalog,
        semantic_target: Callable[[str, str, int, int], tuple[str, int] | None] | None = None,
        semantic_strict: bool = False,
    ) -> None:
        self.catalog = catalog
        self.semantic_target = semantic_target
        self.semantic_strict = semantic_strict

    def resolve_file(self, path: str, source: SourceFile, parsed: ParsedFile) -> FileIndexData:
        symbols = self.catalog.symbol_rows[path]
        by_name = {s.qualified_name: s for s in symbols}
        module_sym = next((s for s in symbols if s.kind == "module"), None)
        if module_sym is None:
            raise ValueError(f"Missing module symbol for {path}")

        bindings, edges, observations = self.resolve_imports(
            path, parsed, source.sha256, module_sym.id
        )
        inherits_edges, inherits_obs = self.resolve_inheritance(
            path, parsed, source.sha256, bindings, by_name
        )
        call_edges, call_obs = self.resolve_calls(
            path, parsed, source.sha256, bindings, by_name, module_sym.id
        )

        chunks = tuple(
            _chunk_record(path, c.start_line, c.end_line, c.text, source.sha256)
            for c in chunk_symbols(parsed.source_text, parsed.declarations)
        )
        return FileIndexData(
            file=source,
            symbols=symbols,
            edges=tuple(edges + inherits_edges + call_edges),
            observations=tuple(observations + inherits_obs + call_obs),
            chunks=chunks,
        )

    def _obs(
        self,
        path: str,
        line: int,
        start_byte: int,
        expression: str,
        digest: str,
        state: str,
        reason: str,
        candidates: tuple[str, ...] = (),
    ) -> Observation:
        return Observation(
            id=_obs_id(path, line, start_byte, expression, state, reason),
            source_path=path,
            start_line=line,
            end_line=line,
            sha256=digest,
            expression=expression,
            state=state,  # type: ignore[arg-type]
            candidates=candidates,
            reason=reason,
        )

    def _edge(
        self,
        src: str,
        dst: str,
        kind: str,
        path: str,
        line: int,
        end_line: int,
        digest: str,
        provenance: str = "syntactic",
    ) -> Edge:
        return Edge(
            src_id=src,
            dst_id=dst,
            kind=kind,  # type: ignore[arg-type]
            provenance=provenance,  # type: ignore[arg-type]
            source_path=path,
            start_line=line,
            end_line=end_line,
            sha256=digest,
        )

    def resolve_imports(
        self, path: str, parsed: ParsedFile, digest: str, module_sym_id: str
    ) -> tuple[dict[str, Binding], list[Edge], list[Observation]]:
        bindings: dict[str, Binding] = {}
        edges: list[Edge] = []
        observations: list[Observation] = []

        for ref in parsed.imports:
            expression = _import_expression(ref)
            if ref.local_scope:
                observations.append(
                    self._obs(
                        path,
                        ref.start_line,
                        ref.start_byte,
                        expression,
                        digest,
                        "unresolved",
                        "function_local_import",
                    )
                )
                continue

            if ref.level > 0:
                candidates = self._relative_module_candidates(path, ref)
            else:
                candidates = (ref.module,) if ref.module else ()

            target_file = next(
                (
                    self.catalog.module_files[m]
                    for m in candidates
                    if m in self.catalog.module_files
                ),
                None,
            )
            if target_file is None and ref.module and ref.level == 0:
                suffix = "." + ref.module
                suffix_matches = sorted(
                    path for mod, path in self.catalog.module_files.items() if mod.endswith(suffix)
                )
                if len(suffix_matches) == 1:
                    target_file = suffix_matches[0]
            if ref.module and not ref.names and target_file is None:
                target_mod = ".".join((*candidates[:1], ref.module)) if candidates else ref.module
                target_file = self.catalog.module_files.get(target_mod)

            if target_file is None:
                observations.append(
                    self._obs(
                        path,
                        ref.start_line,
                        ref.start_byte,
                        expression,
                        digest,
                        "external",
                        "external_or_stdlib_import",
                    )
                )
                continue

            target_mod = self.catalog.file_modules[target_file]
            for bound, original in ref.names:
                submodule = self.catalog.module_files.get(f"{target_mod}.{original}")
                if submodule is not None:
                    sub_sym = self.catalog.module_symbol(submodule)
                    if sub_sym is not None:
                        bindings[bound] = Binding(
                            "module", sub_sym.id, sub_sym.qualified_name, submodule
                        )
                        edges.append(
                            self._edge(
                                module_sym_id,
                                sub_sym.id,
                                "imports",
                                path,
                                ref.start_line,
                                ref.start_line,
                                digest,
                            )
                        )
                    continue
                matches = [
                    s
                    for s in self.catalog.symbols_named(f"{target_mod}.{original}")
                    if s.file_path == target_file and s.kind != "module"
                ]
                if len(matches) == 1:
                    match = matches[0]
                    bindings[bound] = Binding(
                        "symbol", match.id, match.qualified_name, match.file_path
                    )
                    edges.append(
                        self._edge(
                            module_sym_id,
                            match.id,
                            "imports",
                            path,
                            ref.start_line,
                            ref.start_line,
                            digest,
                        )
                    )
                elif len(matches) > 1:
                    observations.append(
                        self._obs(
                            path,
                            ref.start_line,
                            ref.start_byte,
                            expression,
                            digest,
                            "ambiguous",
                            "ambiguous_import_target",
                            tuple(m.id for m in matches),
                        )
                    )
                else:
                    observations.append(
                        self._obs(
                            path,
                            ref.start_line,
                            ref.start_byte,
                            expression,
                            digest,
                            "unresolved",
                            "missing_symbol_in_existing_module",
                            (target_file,),
                        )
                    )

            if not ref.names:
                target_sym = self.catalog.module_symbol(target_file)
                if target_sym is not None:
                    edges.append(
                        self._edge(
                            module_sym_id,
                            target_sym.id,
                            "imports",
                            path,
                            ref.start_line,
                            ref.start_line,
                            digest,
                        )
                    )
                    bound = ref.module_alias or ref.module.split(".")[0]
                    bindings[bound] = Binding(
                        "module", target_sym.id, target_sym.qualified_name, target_file
                    )

        return bindings, edges, observations

    def _relative_module_candidates(self, path: str, ref: ImportRef) -> tuple[str, ...]:
        parts = path.split("/")[:-1]
        if ref.level > len(parts) + 1:
            return ()
        base = parts[: len(parts) - (ref.level - 1)] if ref.level > 1 else parts
        if ref.module:
            return (".".join((*base, ref.module)),)
        return (".".join(base),) if base else ()

    def resolve_inheritance(
        self,
        path: str,
        parsed: ParsedFile,
        digest: str,
        bindings: dict[str, Binding],
        local_symbols: dict[str, SymbolRecord],
    ) -> tuple[list[Edge], list[Observation]]:
        edges: list[Edge] = []
        observations: list[Observation] = []
        module_qual = self.catalog.file_modules.get(path, module_of(path))
        for cls in parsed.class_bases:
            cls_sym = local_symbols.get(f"{module_qual}.{cls.class_name}")
            if cls_sym is None:
                continue
            for base in cls.bases:
                matches = self._resolve_type_expression(base, bindings, local_symbols, module_qual)
                if len(matches) == 1 and matches[0].kind == "class":
                    edges.append(
                        self._edge(
                            cls_sym.id,
                            matches[0].id,
                            "inherits",
                            path,
                            cls.start_line,
                            cls.start_line,
                            digest,
                        )
                    )
                elif len(matches) > 1:
                    observations.append(
                        self._obs(
                            path,
                            cls.start_line,
                            cls.start_byte,
                            base,
                            digest,
                            "ambiguous",
                            "ambiguous_base_class",
                            tuple(m.id for m in matches),
                        )
                    )
                elif base.split(".")[0] in BUILTINS:
                    observations.append(
                        self._obs(
                            path,
                            cls.start_line,
                            cls.start_byte,
                            base,
                            digest,
                            "external",
                            "builtin_base",
                        )
                    )
                else:
                    observations.append(
                        self._obs(
                            path,
                            cls.start_line,
                            cls.start_byte,
                            base,
                            digest,
                            "unresolved",
                            "unknown_base_class",
                        )
                    )
        return edges, observations

    def _resolve_type_expression(
        self,
        expression: str,
        bindings: dict[str, Binding],
        local_symbols: dict[str, SymbolRecord],
        module_qual: str,
    ) -> list[SymbolInfo]:
        qualified_local = f"{module_qual}.{expression}"
        if qualified_local in local_symbols and local_symbols[qualified_local].kind == "class":
            return [self._info(local_symbols[qualified_local])]
        head, _, tail = expression.partition(".")
        if head in bindings:
            binding = bindings[head]
            if binding.kind == "symbol" and not tail:
                info = self.catalog.by_id.get(binding.target_id)
                return [info] if info is not None and info.kind == "class" else []
            qualified = f"{binding.target_qualified}.{tail}" if tail else binding.target_qualified
            matches = [s for s in self.catalog.symbols_named(qualified) if s.kind == "class"]
            return list(matches)
        if not tail:
            matches = [
                s
                for s in self.catalog.symbols_named(f"{module_qual}.{expression}")
                if s.kind == "class"
            ]
            if matches:
                return list(matches)
        return []

    @staticmethod
    def _info(record: SymbolRecord) -> SymbolInfo:
        return SymbolInfo(
            id=record.id,
            file_path=record.file_path,
            qualified_name=record.qualified_name,
            kind=record.kind,
        )

    def resolve_calls(
        self,
        path: str,
        parsed: ParsedFile,
        digest: str,
        bindings: dict[str, Binding],
        local_symbols: dict[str, SymbolRecord],
        module_sym_id: str,
    ) -> tuple[list[Edge], list[Observation]]:
        edges: list[Edge] = []
        observations: list[Observation] = []
        module_qual = self.catalog.file_modules.get(path, module_of(path))
        base_classes = self._base_class_map(path, parsed, bindings, local_symbols, module_qual)

        for call in parsed.calls:
            caller_id = self._caller_id(call, local_symbols, module_sym_id, module_qual)
            if self.semantic_target is not None and path.endswith(".py"):
                lsp_target = self.semantic_target(path, digest, call.start_line, call.column)
                target = None
                if lsp_target is not None:
                    target_path, target_line = lsp_target
                    target = next(
                        (
                            s
                            for s in self.catalog.symbol_rows.get(target_path, ())
                            if s.kind != "module" and s.start_line <= target_line <= s.end_line
                        ),
                        None,
                    )
                if target is not None:
                    edges.append(
                        self._edge(
                            caller_id,
                            target.id,
                            "calls",
                            path,
                            call.start_line,
                            call.end_line,
                            digest,
                            provenance="type_resolved",
                        )
                    )
                    continue
                if self.semantic_strict:
                    observations.append(
                        self._obs(
                            path,
                            call.start_line,
                            call.start_byte,
                            call.expression,
                            digest,
                            "unresolved",
                            "lsp_unresolved",
                        )
                    )
                    continue
            matches, state, reason = self._resolve_call(
                call, path, bindings, local_symbols, module_qual, base_classes
            )
            if len(matches) == 1:
                edges.append(
                    self._edge(
                        caller_id,
                        matches[0].id,
                        "calls",
                        path,
                        call.start_line,
                        call.end_line,
                        digest,
                    )
                )
            elif len(matches) > 1:
                observations.append(
                    self._obs(
                        path,
                        call.start_line,
                        call.start_byte,
                        call.expression,
                        digest,
                        "ambiguous",
                        reason,
                        tuple(m.id for m in matches),
                    )
                )
            else:
                observations.append(
                    self._obs(
                        path,
                        call.start_line,
                        call.start_byte,
                        call.expression,
                        digest,
                        state,
                        reason,
                    )
                )
        return edges, observations

    @staticmethod
    def _caller_id(
        call: CallSite,
        local_symbols: dict[str, SymbolRecord],
        module_sym_id: str,
        module_qual: str,
    ) -> str:
        if call.enclosing_symbol:
            sym = local_symbols.get(call.enclosing_symbol)
            if sym is None:
                sym = local_symbols.get(f"{module_qual}.{call.enclosing_symbol}")
            if sym is not None:
                return sym.id
        return module_sym_id

    def _base_class_map(
        self,
        path: str,
        parsed: ParsedFile,
        bindings: dict[str, Binding],
        local_symbols: dict[str, SymbolRecord],
        module_qual: str,
    ) -> dict[str, tuple[str, ...]]:
        result: dict[str, tuple[str, ...]] = {}
        for cls in parsed.class_bases:
            qual = f"{module_qual}.{cls.class_name}"
            if qual not in local_symbols:
                continue
            bases = tuple(
                m.qualified_name
                for base in cls.bases
                for m in self._resolve_type_expression(base, bindings, local_symbols, module_qual)
                if m.kind == "class"
            )
            result[qual] = bases
        return result

    def _resolve_call(
        self,
        call: CallSite,
        path: str,
        bindings: dict[str, Binding],
        local_symbols: dict[str, SymbolRecord],
        module_qual: str,
        base_classes: dict[str, tuple[str, ...]],
    ) -> tuple[tuple[SymbolInfo, ...], str, str]:

        if "__import__" in call.expression or "importlib" in call.expression:
            return (), "dynamic", "dynamic_import_call"

        if call.receiver in {"self", "cls"} and call.enclosing_class:
            class_qual = f"{module_qual}.{call.enclosing_class}"
            matches = list(self.catalog.symbols_named(f"{class_qual}.{call.callee}"))
            for base_qual in base_classes.get(class_qual, ()):
                matches.extend(self.catalog.symbols_named(f"{base_qual}.{call.callee}"))
            unique = {m.id: m for m in matches}
            if unique:
                return tuple(unique.values()), "ambiguous", "ambiguous_method_candidate"
            return (), "unresolved", "missing_method"

        if call.expression.startswith("super("):
            class_qual = f"{module_qual}.{call.enclosing_class}" if call.enclosing_class else ""
            matches = [
                m
                for base_qual in base_classes.get(class_qual, ())
                for m in self.catalog.symbols_named(f"{base_qual}.{call.callee}")
            ]
            unique = {m.id: m for m in matches}
            if unique:
                return tuple(unique.values()), "ambiguous", "ambiguous_super_method"
            return (), "unresolved", "super_method_unresolved"

        if call.receiver is not None:
            receiver = call.receiver
            constructor_receiver = receiver.endswith("()")
            if constructor_receiver:
                receiver = receiver[:-2]
            binding = bindings.get(receiver)
            if binding is None:
                return (), "unresolved", "unknown_receiver"
            qualified = f"{binding.target_qualified}.{call.callee}"
            matches = [
                m
                for m in self.catalog.symbols_named(qualified)
                if binding.file_path is None or m.file_path == binding.file_path
            ]
            if len(matches) == 1:
                reason = (
                    "constructor_receiver_member"
                    if constructor_receiver
                    else "module_or_class_member"
                )
                return ((matches[0],), "resolved", reason)
            if len(matches) > 1:
                return tuple(matches), "ambiguous", "ambiguous_member"
            return (), "unresolved", "missing_member_in_existing_target"

        for candidate in (
            f"{module_qual}.{call.enclosing_symbol}.{call.callee}" if call.enclosing_symbol else "",
            f"{module_qual}.{call.callee}",
            call.callee,
        ):
            if not candidate:
                continue
            if candidate in local_symbols and candidate != module_qual:
                return ((self._info(local_symbols[candidate]),), "resolved", "local_definition")
            matches = [s for s in self.catalog.symbols_named(candidate) if s.file_path == path]
            if len(matches) == 1:
                return ((matches[0],), "resolved", "module_definition")
            if len(matches) > 1:
                return tuple(matches), "ambiguous", "ambiguous_local_call"

        binding = bindings.get(call.callee)
        if binding is not None and binding.kind == "symbol":
            info = self.catalog.by_id.get(binding.target_id)
            if info is not None:
                return ((info,), "resolved", "imported_symbol")

        if call.callee in BUILTINS:
            return (), "external", "builtin_call"
        return (), "unresolved", "unknown_callee"


def _chunk_record(path: str, start_line: int, end_line: int, text: str, digest: str) -> ChunkRecord:
    return ChunkRecord(
        id=symbol_id(digest, f"{path}:{start_line}-{end_line}", 0),
        file_path=path,
        symbol_id=None,
        start_line=start_line,
        end_line=end_line,
        sha256=digest,
        text=text,
        token_count=count_tokens(text),
    )


def _import_expression(ref: ImportRef) -> str:
    if ref.module:
        prefix = "." * ref.level + ref.module
        return f"from {prefix} import " + ", ".join(
            f"{orig} as {b}" if b != orig else orig for b, orig in ref.names
        )
    return "import " + ", ".join(f"{orig} as {b}" if b != orig else orig for b, orig in ref.names)


def parse_python(source: bytes) -> ParsedFile:
    """Parse Python source with tree-sitter."""
    return PythonAdapter().parse(source)
