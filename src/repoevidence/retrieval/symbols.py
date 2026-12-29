"""Symbol-name candidates and their 1-hop graph neighbors for evidence assembly."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from repoevidence.retrieval.chunking import MAX_SYMBOL_CHUNK_LINES
from repoevidence.retrieval.lexical import STOPWORDS, ScoredChunk
from repoevidence.store.freshness import FreshnessReport
from repoevidence.store.index import IndexStore

PHRASE_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_.]*\b")
MAX_SYMBOL_CANDIDATES = 8
MAX_NEIGHBORS = 12
GENERIC_TERMS = frozenset(
    {
        "function",
        "method",
        "class",
        "interface",
        "declaration",
        "type",
        "callback",
        "entry",
        "point",
        "where",
        "does",
        "what",
        "how",
        "when",
        "code",
        "implementation",
        "handler",
        "request",
        "response",
        "value",
        "name",
        "data",
        "file",
        "module",
    }
)


def query_phrases(query: str) -> list[str]:
    """Extract dotted and simple identifier candidates, longest first."""
    phrases = [p.strip(".") for p in PHRASE_RE.findall(query)]
    excluded = STOPWORDS | GENERIC_TERMS
    return sorted(
        {p for p in phrases if len(p) >= 3 and p.lower() not in excluded},
        key=lambda p: (-len(p), p),
    )


def _read_symbol_text(
    root: Path, path: str, start_line: int, end_line: int, digest: str
) -> str | None:
    target = (root / path).resolve()
    if not target.is_relative_to(root.resolve()) or not target.is_file():
        return None
    raw = target.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        return None
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return "\n".join(lines[max(0, start_line - 1) : end_line])


def symbol_candidates(
    store: IndexStore,
    root: Path,
    query: str,
    lexical_top: float,
    freshness: FreshnessReport,
) -> list[ScoredChunk]:
    """Surface exact symbol definitions named in the query plus direct graph neighbors."""
    stale = set(freshness.stale_files) | set(freshness.missing_files)
    anchor = max(lexical_top, 1.0)
    phrases = query_phrases(query)
    found: dict[tuple[str, int, int], tuple[float, ScoredChunk]] = {}
    anchors: list[tuple[str, str, float]] = []

    for phrase in phrases:
        for symbol in store.find_symbols(name=phrase.split(".")[-1], limit=40):
            name = symbol.qualified_name
            suffix_match = name.endswith("." + phrase)
            exact_name = name.rsplit(".", 1)[-1] == phrase
            if not (suffix_match or exact_name):
                continue
            if symbol.file_path in stale:
                continue
            file_row = store.get_file(symbol.file_path)
            if file_row is None:
                continue
            boost = 3.0 if suffix_match and "." in phrase else (1.0 if exact_name else 0.1)
            score = anchor * (1.0 + boost)
            added = False
            for start in range(symbol.start_line, symbol.end_line + 1, MAX_SYMBOL_CHUNK_LINES):
                end = min(start + MAX_SYMBOL_CHUNK_LINES - 1, symbol.end_line)
                text = _read_symbol_text(root, symbol.file_path, start, end, file_row.sha256)
                if not text or not text.strip():
                    continue
                key = (symbol.file_path, start, end)
                part_score = score - 0.01 * ((start - symbol.start_line) // MAX_SYMBOL_CHUNK_LINES)
                if key not in found or part_score > found[key][0]:
                    found[key] = (
                        part_score,
                        ScoredChunk(
                            path=symbol.file_path,
                            start_line=start,
                            end_line=end,
                            sha256=file_row.sha256,
                            text=text,
                            score=part_score,
                            reason="symbol_name",
                        ),
                    )
                added = True
            if added:
                anchors.append((symbol.id, symbol.file_path, score))
            break  # one best match per phrase

    ranked = sorted(found.values(), key=lambda pair: -pair[0])[:MAX_SYMBOL_CANDIDATES]
    candidates = [chunk for _, chunk in ranked]
    for symbol_id, _path, score in anchors[:4]:
        for direction, edges in (
            ("in", store.edges_to(symbol_id)[:MAX_NEIGHBORS]),
            ("out", store.edges_from(symbol_id)[:MAX_NEIGHBORS]),
        ):
            for edge in edges:
                target_id = edge.src_id if direction == "in" else edge.dst_id
                target = store.get_symbol(target_id)
                if target is None or target.file_path in stale:
                    continue
                file_row = store.get_file(target.file_path)
                if file_row is None:
                    continue
                text = _read_symbol_text(
                    root, target.file_path, target.start_line, target.end_line, file_row.sha256
                )
                if not text or not text.strip():
                    continue
                candidates.append(
                    ScoredChunk(
                        path=target.file_path,
                        start_line=target.start_line,
                        end_line=target.end_line,
                        sha256=file_row.sha256,
                        text=text,
                        score=0.6 * score,
                        reason=f"graph_{edge.kind}_{direction}",
                    )
                )
    return candidates
