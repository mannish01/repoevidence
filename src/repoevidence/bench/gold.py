"""Load and validate human-labeled benchmark queries."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

QUERY_TYPES = frozenset({"exact_symbol", "cross_file", "conceptual", "impact", "adversarial"})


class GoldError(Exception):
    """Raised when the gold query set is invalid."""


@dataclass(frozen=True)
class SpanRef:
    path: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class GoldQuery:
    id: str
    fixture: str
    query: str
    type: str
    required_spans: tuple[SpanRef, ...]
    required_symbols: tuple[str, ...]
    distractor_paths: tuple[str, ...]
    notes: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "fixture": self.fixture,
            "query": self.query,
            "type": self.type,
            "required_spans": [
                {"path": s.path, "start_line": s.start_line, "end_line": s.end_line}
                for s in self.required_spans
            ],
            "required_symbols": list(self.required_symbols),
            "distractor_paths": list(self.distractor_paths),
            "notes": self.notes,
        }


def load_gold(path: Path) -> list[GoldQuery]:
    queries: list[GoldQuery] = []
    with path.open("r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError as exc:
                raise GoldError(f"{path}:{number}: invalid JSON: {exc}") from exc
            queries.append(
                GoldQuery(
                    id=str(data["id"]),
                    fixture=str(data["fixture"]),
                    query=str(data["query"]),
                    type=str(data["type"]),
                    required_spans=tuple(
                        SpanRef(
                            path=str(s["path"]),
                            start_line=int(s["start_line"]),
                            end_line=int(s["end_line"]),
                        )
                        for s in data["required_spans"]
                    ),
                    required_symbols=tuple(str(s) for s in data.get("required_symbols", [])),
                    distractor_paths=tuple(str(p) for p in data.get("distractor_paths", [])),
                    notes=str(data.get("notes", "")),
                )
            )
    return queries


def validate_gold(queries: list[GoldQuery], fixture_root: Path, fixture_id: str) -> list[str]:
    """Validate paths and line ranges against an extracted fixture; return errors."""
    errors: list[str] = []
    seen: set[str] = set()
    root = fixture_root.resolve()

    for q in queries:
        if q.id in seen:
            errors.append(f"duplicate query id: {q.id}")
        seen.add(q.id)
        if q.fixture != fixture_id:
            errors.append(f"{q.id}: fixture mismatch {q.fixture} != {fixture_id}")
        if q.type not in QUERY_TYPES:
            errors.append(f"{q.id}: unknown query type {q.type}")
        if not q.query.strip() or not q.required_spans:
            errors.append(f"{q.id}: empty query or required_spans")

        for span in (*q.required_spans, *(SpanRef(p, 1, 1) for p in q.distractor_paths)):
            candidate = (root / span.path).resolve()
            if not candidate.is_relative_to(root):
                errors.append(f"{q.id}: path escapes fixture root: {span.path}")
                continue
            if not candidate.is_file():
                errors.append(f"{q.id}: missing file: {span.path}")
                continue
            line_count = len(candidate.read_text(encoding="utf-8", errors="replace").splitlines())
            if not (1 <= span.start_line <= span.end_line <= line_count):
                errors.append(
                    f"{q.id}: invalid span {span.path}:{span.start_line}-{span.end_line} "
                    f"(max {line_count})"
                )
    return errors
