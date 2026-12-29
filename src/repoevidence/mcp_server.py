"""Read-only MCP server exposing the index to Claude Code, Codex and other clients."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from repoevidence.config import DEFAULT_BUDGET, index_path
from repoevidence.retrieval.assemble import assemble_context
from repoevidence.semantic.provider import LspProvider
from repoevidence.store.freshness import check_freshness
from repoevidence.store.index import IndexStore


class RepoEvidenceMCP:
    def __init__(self, root: Path, cache_dir: Path | None = None) -> None:
        self.root = root.resolve()
        self.store = IndexStore(index_path(self.root, cache_dir))
        self.store.open(create=False)
        self.mcp = FastMCP("repoevidence")
        self._register()

    def _symbol_name(self, symbol_id: str) -> str:
        symbol = self.store.get_symbol(symbol_id)
        return symbol.qualified_name if symbol is not None else symbol_id

    def _register(self) -> None:
        @self.mcp.tool()
        def repoe_overview() -> dict[str, Any]:
            """Index counts and freshness for the configured repository."""
            freshness = check_freshness(self.store, str(self.root))
            return {
                "files": len(list(self.store.iter_files())),
                "symbols": len(list(self.store.iter_symbols())),
                "edges": len(list(self.store.iter_edges())),
                "observations": len(list(self.store.iter_observations())),
                "freshness": freshness.state,
                "stale_files": list(freshness.stale_files),
                "lsp_status": LspProvider(self.root).status(),
            }

        @self.mcp.tool()
        def repoe_find_symbols(
            name: str, kind: str | None = None, limit: int = 50
        ) -> list[dict[str, Any]]:
            """Find symbols by name substring and optional kind."""
            rows = self.store.find_symbols(name=name, kind=kind, limit=min(limit, 200))  # type: ignore[arg-type]
            return [
                {
                    "id": s.id,
                    "qualified_name": s.qualified_name,
                    "kind": s.kind,
                    "path": s.file_path,
                    "start_line": s.start_line,
                    "end_line": s.end_line,
                    "provenance": s.provenance,
                }
                for s in rows
            ]

        @self.mcp.tool()
        def repoe_get_callers(symbol_name: str, limit: int = 50) -> dict[str, Any]:
            """Return confirmed callers of matching symbols, plus uncertain observations."""
            symbols = self.store.find_symbols(name=symbol_name, limit=10)
            edges = [e for s in symbols for e in self.store.edges_to(s.id, "calls")][:limit]
            confirmed = [
                {
                    "caller": self._symbol_name(e.src_id),
                    "path": e.source_path,
                    "start_line": e.start_line,
                    "provenance": e.provenance,
                }
                for e in edges
            ]
            uncertain = [
                {
                    "expression": o.expression,
                    "path": o.source_path,
                    "line": o.start_line,
                    "state": o.state,
                    "reason": o.reason,
                }
                for o in self.store.iter_observations()
                if o.reason.startswith("ambiguous")
            ][:limit]
            return {"confirmed": confirmed, "uncertain": uncertain}

        @self.mcp.tool()
        def repoe_get_callees(symbol_name: str, limit: int = 50) -> dict[str, Any]:
            """Return confirmed callees of matching symbols."""
            symbols = self.store.find_symbols(name=symbol_name, limit=10)
            edges = [e for s in symbols for e in self.store.edges_from(s.id, "calls")][:limit]
            return {
                "confirmed": [
                    {
                        "callee": self._symbol_name(e.dst_id),
                        "path": e.source_path,
                        "start_line": e.start_line,
                        "provenance": e.provenance,
                    }
                    for e in edges
                ]
            }

        @self.mcp.tool()
        def repoe_get_context(
            question: str,
            budget: int = DEFAULT_BUDGET,
            profile: str = "auto",
            rerank: bool = False,
        ) -> dict[str, Any]:
            """Return fresh, token-budgeted source evidence with hashes for a question."""
            return assemble_context(
                self.store, self.root, question, budget=budget, profile=profile, rerank=rerank
            ).to_dict()

        @self.mcp.tool()
        def repoe_check_freshness() -> dict[str, Any]:
            """Check whether the index matches current source files on disk."""
            report = check_freshness(self.store, str(self.root))
            return {
                "state": report.state,
                "stale_files": list(report.stale_files),
                "missing_files": list(report.missing_files),
                "new_files": list(report.new_files),
            }

    def run(self) -> None:
        self.mcp.run(transport="stdio")

    def close(self) -> None:
        self.store.close()
