"""Typed graph facts and uncertainty records."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

EdgeKind = Literal["imports", "calls", "inherits", "references"]
Provenance = Literal["syntactic", "type_resolved", "inferred"]
ObservationState = Literal["ambiguous", "unresolved", "external", "dynamic"]
SymbolKind = Literal["module", "class", "function", "method"]


@dataclass(frozen=True)
class SourceFile:
    path: str
    sha256: str
    size: int
    mtime_ns: int
    language: str


@dataclass(frozen=True)
class SymbolRecord:
    id: str
    file_path: str
    qualified_name: str
    kind: SymbolKind
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    node_path: str
    signature_hash: str
    provenance: Provenance = "syntactic"


@dataclass(frozen=True)
class Edge:
    src_id: str
    dst_id: str
    kind: EdgeKind
    provenance: Provenance
    source_path: str
    start_line: int
    end_line: int
    sha256: str


@dataclass(frozen=True)
class Observation:
    id: str
    source_path: str
    start_line: int
    end_line: int
    sha256: str
    expression: str
    state: ObservationState
    candidates: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class ChunkRecord:
    id: str
    file_path: str
    symbol_id: str | None
    start_line: int
    end_line: int
    sha256: str
    text: str
    token_count: int


@dataclass(frozen=True)
class FileIndexData:
    """All derived rows for one file, written atomically together."""

    file: SourceFile
    symbols: tuple[SymbolRecord, ...]
    edges: tuple[Edge, ...]
    observations: tuple[Observation, ...]
    chunks: tuple[ChunkRecord, ...]
