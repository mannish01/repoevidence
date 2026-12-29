"""S0 CPU-only retrieval baselines: BM25 and a lexical + file-neighbor proxy.

The `lexical_graph` baseline is an intentionally simple proxy until the real AST
code graph lands in Slice 1: it expands top BM25 hits with chunks from files
that import or are imported by them (detected by regex). Both baselines share
the same query expansion, candidate cap, dedup rules and exact token budget.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from repoevidence.bench.chunking import Chunk, chunk_repository
from repoevidence.bench.metrics import ReturnedSpan
from repoevidence.retrieval.lexical import expand_query
from repoevidence.retrieval.tokenizer import count_tokens

MAX_CANDIDATES = 60
MAX_SPANS = 12
DEFAULT_BUDGET = 1200

IMPORT_RE = re.compile(
    r"""^\s*(?:from\s+[\w./-]+\s+import\s+\w+|import\s+[\w./-]+|"""
    r"""const\s+\w+\s*=\s*require\(['"][^'"]+['"]\)|import\s+.*?from\s+['"][^'"]+['"]|"""
    r"""import\s+(?:\w+\s+)?["'][^"']+["'])""",
    re.MULTILINE,
)
IMPORT_BLOCK_RE = re.compile(r"^import\s*\((.*?)^\)", re.MULTILINE | re.DOTALL)


def _fts_match(tokens: list[str]) -> str:
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in tokens)


def _format_span(span: ReturnedSpan, text: str) -> str:
    return f"{span.path}:{span.start_line}-{span.end_line}\n{text}\n"


def dedup_and_assemble(
    candidates: list[tuple[ReturnedSpan, str]], budget: int = DEFAULT_BUDGET
) -> tuple[list[ReturnedSpan], int]:
    """Deterministically dedup overlapping spans and fit the exact token budget."""
    ordered = sorted(
        candidates, key=lambda item: (-item[0].score, item[0].path, item[0].start_line)
    )
    accepted: list[ReturnedSpan] = []
    used = 0
    for span, text in ordered:
        if len(accepted) >= MAX_SPANS:
            break
        if any(
            span.path == prev.path
            and span.start_line <= prev.end_line
            and prev.start_line <= span.end_line
            for prev in accepted
        ):
            continue
        tokens = count_tokens(_format_span(span, text))
        if used + tokens > budget:
            continue
        accepted.append(span)
        used += tokens
    return accepted, used


def _import_stems(line: str) -> list[str]:
    """Extract candidate module/file stems from one import statement."""
    stems: list[str] = []
    pattern = r"""['"]([^'"]+)['"]|(?:\bfrom\s+|\bimport\s+)([\w./-]+)"""
    for quoted, bare in re.findall(pattern, line):
        raw = (quoted or bare).strip().lstrip(".")
        stem = raw.rstrip("/").split("/")[-1].split(".")[0]
        if len(stem) >= 3:
            stems.append(stem)
    return stems


def _file_imports(path: Path, extensions: tuple[str, ...]) -> dict[str, set[str]]:
    """Map each file to other local files whose stem appears in an import line."""
    root = path.resolve()
    sources = [p for p in root.rglob("*") if p.is_file() and p.suffix in extensions]
    by_stem: dict[str, list[str]] = defaultdict(list)
    for source in sources:
        rel = source.relative_to(root).as_posix()
        by_stem[source.stem].append(rel)

    graph: dict[str, set[str]] = {p.relative_to(root).as_posix(): set() for p in sources}
    for source in sources:
        rel = source.relative_to(root).as_posix()
        text = source.read_text(encoding="utf-8", errors="replace")
        import_lines = [m.group(0) for m in IMPORT_RE.finditer(text)]
        import_lines.extend(m.group(1) for m in IMPORT_BLOCK_RE.finditer(text))
        for line in import_lines:
            for stem in _import_stems(line):
                for target in by_stem.get(stem, []):
                    if target != rel:
                        graph[rel].add(target)
    return graph


class BM25Baseline:
    name = "bm25_only"

    def __init__(self, root: Path, extensions: tuple[str, ...]) -> None:
        self.root = root.resolve()
        self.chunks = chunk_repository(self.root, extensions)
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            "CREATE VIRTUAL TABLE fts USING fts5("
            "path UNINDEXED, start_line UNINDEXED, end_line UNINDEXED, "
            "sha256 UNINDEXED, text)"
        )
        self.conn.executemany(
            "INSERT INTO fts(path, start_line, end_line, sha256, text) VALUES (?, ?, ?, ?, ?)",
            [(c.path, c.start_line, c.end_line, c.sha256, c.text) for c in self.chunks],
        )
        self.conn.commit()

    def candidates(self, query: str) -> list[tuple[ReturnedSpan, str]]:
        tokens = expand_query(query)
        if not tokens:
            return []
        rows = self.conn.execute(
            "SELECT path, start_line, end_line, sha256, text, -bm25(fts) "
            "FROM fts WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?",
            (_fts_match(tokens), MAX_CANDIDATES),
        ).fetchall()
        return [
            (
                ReturnedSpan(
                    path=row[0],
                    start_line=row[1],
                    end_line=row[2],
                    sha256=row[3],
                    score=float(row[5]),
                    reason="bm25",
                ),
                row[4],
            )
            for row in rows
        ]

    def retrieve(self, query: str, budget: int = DEFAULT_BUDGET) -> tuple[list[ReturnedSpan], int]:
        return dedup_and_assemble(self.candidates(query), budget)

    def close(self) -> None:
        self.conn.close()


class LexicalGraphBaseline(BM25Baseline):
    name = "lexical_graph"

    def __init__(self, root: Path, extensions: tuple[str, ...]) -> None:
        super().__init__(root, extensions)
        self.imports = _file_imports(self.root, extensions)
        self.reverse: dict[str, set[str]] = defaultdict(set)
        for src, dsts in self.imports.items():
            for dst in dsts:
                self.reverse[dst].add(src)
        self.by_path: dict[str, list[Chunk]] = defaultdict(list)
        for chunk in self.chunks:
            self.by_path[chunk.path].append(chunk)

    def candidates(self, query: str) -> list[tuple[ReturnedSpan, str]]:
        base = super().candidates(query)
        tokens = expand_query(query)
        if not base or not tokens:
            return base
        anchors = list(dict.fromkeys(span.path for span, _ in base[:12]))[:3]
        neighbors: set[str] = set()
        for anchor in anchors:
            neighbors.update(self.imports.get(anchor, set()))
            neighbors.update(self.reverse.get(anchor, set()))
        anchor_score = max(span.score for span, _ in base[:12])
        extra: list[tuple[ReturnedSpan, str]] = []
        for path in sorted(neighbors):
            for chunk in self.by_path.get(path, []):
                hits = sum(token in chunk.text.lower() for token in tokens)
                if not hits:
                    continue
                score = 0.5 * anchor_score * (hits / len(tokens))
                extra.append(
                    (
                        ReturnedSpan(
                            path=chunk.path,
                            start_line=chunk.start_line,
                            end_line=chunk.end_line,
                            sha256=chunk.sha256,
                            score=score,
                            reason="import_neighbor",
                        ),
                        chunk.text,
                    )
                )
        return base + extra
