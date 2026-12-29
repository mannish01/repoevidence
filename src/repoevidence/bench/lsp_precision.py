"""Measure syntactic/LSP call-edge precision against an opt-in LSP ground truth."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import tree_sitter
import tree_sitter_python

from repoevidence.config import index_path
from repoevidence.semantic.provider import LspProvider
from repoevidence.store.index import IndexStore

_PARSER = tree_sitter.Parser(tree_sitter.Language(tree_sitter_python.language()))


def _call_edges(root: Path) -> list[tuple[str, int, str, str]]:
    with IndexStore(index_path(root)) as store:
        symbols = {s.id: s for s in store.iter_symbols()}
        return [
            (e.source_path, e.start_line, symbols[e.dst_id].file_path, e.provenance)
            for e in store.iter_edges()
            if e.kind == "calls" and e.dst_id in symbols
        ]


def measure_resolved_edge_precision(
    root: Path,
    *,
    timeout: float = 2.0,
    limit: int = 60,
    binary: str | Sequence[str] | None = None,
) -> dict[str, Any]:
    """Compare confirmed call edges with pyright definitions at exact callee positions."""
    root = root.resolve()
    with IndexStore(index_path(root)) as store:
        symbols = {s.id: s for s in store.iter_symbols()}
        # Keyed by (path, line, callee_name) to disambiguate multiple calls per line.
        confirmed: dict[tuple[str, int, str], list[tuple[str, str]]] = defaultdict(list)
        for edge in store.iter_edges():
            if edge.kind != "calls" or edge.dst_id not in symbols:
                continue
            dst = symbols[edge.dst_id]
            callee = dst.qualified_name.rsplit(".", 1)[-1]
            confirmed[(edge.source_path, edge.start_line, callee)].append(
                (dst.file_path, edge.provenance)
            )
        files = {f.path: (f, (root / f.path).read_bytes()) for f in store.iter_files()}

    checked = agree = unavailable = 0
    by_provenance: dict[str, list[int]] = {}
    with LspProvider(root, binary=binary, timeout=timeout) as lsp:
        if not lsp.start():
            return {"lsp_status": lsp.status(), "checked": 0, "precision": None}
        for path, (file_row, raw) in sorted(files.items()):
            stack = [_PARSER.parse(raw).root_node]
            while stack:
                node = stack.pop()
                stack.extend(node.children)
                if node.type != "call" or checked + unavailable >= limit:
                    continue
                func = node.child_by_field_name("function")
                if func is None:
                    continue
                ident = func.child_by_field_name("attribute") if func.type == "attribute" else func
                if ident is None or ident.type != "identifier":
                    continue
                line = ident.start_point.row + 1
                ident_text = ident.text or b""
                callee = ident_text.decode("utf-8", errors="replace")
                expected = confirmed.get((path, line, callee), [])
                if not expected:
                    continue
                result = lsp.definition(path, file_row.sha256, line, ident.start_point.column)
                if result is None:
                    unavailable += 1
                    continue
                checked += 1
                result_paths = {r.path for r in result}
                if any(dst_path in result_paths for dst_path, _ in expected):
                    agree += 1
                for dst_path, prov in expected:
                    bucket = by_provenance.setdefault(prov, [0, 0])
                    bucket[0] += 1
                    bucket[1] += int(dst_path in result_paths)
    return {
        "lsp_status": lsp.status(),
        "checked": checked,
        "agree": agree,
        "unavailable": unavailable,
        "precision": round(agree / checked, 4) if checked else None,
        "type_resolved_edges": sum(1 for e in _call_edges(root) if e[3] == "type_resolved"),
        "by_provenance": {
            prov: round(hits / total, 4) if total else None
            for prov, (total, hits) in sorted(by_provenance.items())
        },
    }
