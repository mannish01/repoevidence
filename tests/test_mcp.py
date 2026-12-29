from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

mcp = pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402


def test_real_stdio_mcp_handshake(tmp_path: Path) -> None:
    (tmp_path / "calc.py").write_text(
        "def compute_total(items):\n    return sum(items)\n", encoding="utf-8"
    )
    from repoevidence.graph.builder import build_index

    build_index(tmp_path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "repoevidence.cli", "mcp", str(tmp_path)],
    )

    async def exercise() -> tuple[list[str], dict[str, object]]:
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = await session.list_tools()
            result = await session.call_tool("repoe_check_freshness", {})
            return [t.name for t in tools.tools], result.structuredContent or {}

    names, freshness = asyncio.run(exercise())
    assert "repoe_get_context" in names
    assert "repoe_overview" in names
    assert len(names) == 6  # read-only tools only
    assert freshness["state"] == "FRESH"
