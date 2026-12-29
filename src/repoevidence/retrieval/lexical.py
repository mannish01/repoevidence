"""FTS5 BM25 lexical retrieval over the SQLite index."""

from __future__ import annotations

import re
from dataclasses import dataclass

from repoevidence.store.index import IndexStore

TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "into",
        "does",
        "where",
        "what",
        "when",
        "how",
        "are",
        "was",
        "its",
        "their",
        "there",
        "before",
        "after",
        "which",
        "via",
        "used",
        "use",
        "is",
        "in",
        "on",
        "to",
        "of",
        "by",
        "at",
    }
)


@dataclass(frozen=True)
class ScoredChunk:
    path: str
    start_line: int
    end_line: int
    sha256: str
    text: str
    score: float
    reason: str


def expand_query(query: str) -> list[str]:
    """Lowercase and split identifier-style tokens; shared by all baselines."""
    expanded: list[str] = []
    for raw in query.replace("-", " ").split():
        for part in re.split(r"[_\W]+", raw):
            for piece in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\b)|\d+", part):
                token = piece.lower()
                if len(token) >= 2 and token not in STOPWORDS and token not in expanded:
                    expanded.append(token)
    return expanded[:16]


def fts_match(tokens: list[str]) -> str:
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in tokens)


def search(store: IndexStore, query: str, limit: int = 60) -> list[ScoredChunk]:
    tokens = expand_query(query)
    if not tokens:
        return []
    return [
        ScoredChunk(
            path=row["path"],
            start_line=row["start_line"],
            end_line=row["end_line"],
            sha256=row["sha256"],
            text=row["text"],
            score=float(row["score"]),
            reason="bm25",
        )
        for row in store.fts_search(fts_match(tokens), limit=limit)
    ]
