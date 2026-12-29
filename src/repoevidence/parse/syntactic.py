"""Typed output of syntactic parsing and adapter registry."""

from __future__ import annotations

from dataclasses import dataclass, field

from repoevidence.graph.model import SymbolKind


@dataclass(frozen=True)
class Declaration:
    qualified_name: str
    kind: SymbolKind
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    node_path: str
    signature_hash: str
    enclosing_class: str | None = None
    is_classmethod: bool = False
    is_staticmethod: bool = False


@dataclass(frozen=True)
class ImportRef:
    module: str
    names: tuple[tuple[str, str], ...]  # (bound_name, original_name)
    level: int
    start_line: int
    start_byte: int
    local_scope: bool = False
    module_alias: str = ""


@dataclass(frozen=True)
class CallSite:
    expression: str
    callee: str
    receiver: str | None
    start_line: int
    end_line: int
    start_byte: int
    enclosing_symbol: str | None
    enclosing_class: str | None
    column: int = 0


@dataclass(frozen=True)
class ClassBases:
    class_name: str
    bases: tuple[str, ...]
    start_line: int
    start_byte: int


@dataclass
class ParsedFile:
    declarations: list[Declaration] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)
    calls: list[CallSite] = field(default_factory=list)
    class_bases: list[ClassBases] = field(default_factory=list)
    source_text: str = ""


class LanguageAdapter:
    """Protocol implemented by each tree-sitter language adapter."""

    language: str

    def parse(self, source: bytes) -> ParsedFile:
        raise NotImplementedError
