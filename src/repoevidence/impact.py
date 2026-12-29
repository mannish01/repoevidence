"""Read-only, evidence-backed impact analysis for unified diffs."""

from __future__ import annotations

import re
from dataclasses import dataclass

from repoevidence.store.freshness import FreshnessReport, check_freshness
from repoevidence.store.index import IndexStore

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
PLUS_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")


@dataclass(frozen=True)
class DiffChange:
    path: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class ImpactItem:
    path: str
    start_line: int
    end_line: int
    sha256: str
    symbol: str
    provenance: str
    reason: str
    depth: int
    is_test: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "sha256": self.sha256,
            "symbol": self.symbol,
            "provenance": self.provenance,
            "reason": self.reason,
            "depth": self.depth,
            "is_test": self.is_test,
        }


@dataclass(frozen=True)
class ImpactReport:
    index_status: str
    changed_files: tuple[str, ...]
    affected: tuple[ImpactItem, ...]
    uncertain: tuple[ImpactItem, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "index_status": self.index_status,
            "changed_files": list(self.changed_files),
            "affected": [item.to_dict() for item in self.affected],
            "uncertain": [item.to_dict() for item in self.uncertain],
        }


def parse_unified_diff(diff_text: str) -> tuple[DiffChange, ...]:
    """Extract changed files and added/modified line ranges from a unified diff."""
    changes: list[DiffChange] = []
    current: str | None = None
    for line in diff_text.splitlines():
        plus = PLUS_FILE_RE.match(line)
        if plus:
            current = plus.group(1).strip()
            continue
        if current is None:
            continue
        hunk = HUNK_RE.match(line)
        if not hunk:
            continue
        start = int(hunk.group(1))
        count = int(hunk.group(2) or 1)
        if count == 0:  # deletion-only hunk; use the preceding line as anchor
            changes.append(DiffChange(current, max(1, start - 1), max(1, start - 1)))
        else:
            changes.append(DiffChange(current, start, start + count - 1))
    return tuple(changes)


def _is_test(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    return any(p == "tests" or p.startswith("test_") or p.endswith("_test.py") for p in parts)


def analyze_diff(
    store: IndexStore,
    root: str,
    diff_text: str,
    freshness: FreshnessReport | None = None,
    max_depth: int = 2,
) -> ImpactReport:
    """Walk confirmed reverse edges from symbols overlapping the diff's changed lines."""
    report = freshness or check_freshness(store, root)
    stale = set(report.stale_files) | set(report.missing_files)
    changes = parse_unified_diff(diff_text)
    changed_files = tuple(dict.fromkeys(c.path for c in changes))
    if not changes:
        return ImpactReport(report.state, (), (), ())

    seed_ids: set[str] = set()
    for change in changes:
        if change.path in stale:
            continue
        for symbol in store.symbols_in_range(change.path, change.start_line, change.end_line):
            seed_ids.add(symbol.id)

    affected: dict[tuple[str, int, int, str], ImpactItem] = {}
    frontier = [(symbol_id, 0) for symbol_id in seed_ids]
    seen: set[str] = set(seed_ids)
    while frontier:
        target_id, depth = frontier.pop(0)
        if depth > max_depth:
            continue
        for edge in store.edges_to(target_id):
            if edge.source_path in stale:
                continue
            caller = store.get_symbol(edge.src_id)
            if caller is None or caller.kind == "module":
                continue
            key = (caller.file_path, caller.start_line, caller.end_line, caller.qualified_name)
            if key not in affected or depth < affected[key].depth:
                affected[key] = ImpactItem(
                    path=caller.file_path,
                    start_line=caller.start_line,
                    end_line=caller.end_line,
                    sha256=edge.sha256,
                    symbol=caller.qualified_name,
                    provenance=edge.provenance,
                    reason=edge.kind,
                    depth=depth + 1,
                    is_test=_is_test(caller.file_path),
                )
            if depth + 1 < max_depth and edge.src_id not in seen:
                seen.add(edge.src_id)
                frontier.append((edge.src_id, depth + 1))

    uncertain: list[ImpactItem] = []
    for obs in store.iter_observations():
        if obs.source_path in stale or obs.state not in {"ambiguous", "unresolved"}:
            continue
        if not (set(obs.candidates) & seed_ids or obs.source_path in changed_files):
            continue
        uncertain.append(
            ImpactItem(
                path=obs.source_path,
                start_line=obs.start_line,
                end_line=obs.end_line,
                sha256=obs.sha256,
                symbol=obs.expression,
                provenance="observation",
                reason=obs.reason,
                depth=0,
                is_test=_is_test(obs.source_path),
            )
        )

    ordered = sorted(
        affected.values(),
        key=lambda item: (item.depth, item.path, item.start_line, item.symbol),
    )
    return ImpactReport(
        report.state,
        changed_files,
        tuple(ordered),
        tuple(sorted(uncertain, key=lambda item: (item.path, item.start_line))),
    )
