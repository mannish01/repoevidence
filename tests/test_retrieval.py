from __future__ import annotations

from pathlib import Path

from repoevidence.graph.builder import build_index
from repoevidence.parse.languages.python import PythonAdapter
from repoevidence.retrieval.assemble import assemble_context
from repoevidence.retrieval.chunking import chunk_symbols
from repoevidence.retrieval.tokenizer import count_tokens
from repoevidence.store.index import IndexStore


def _format(span: object) -> str:
    return f"{span.path}:{span.start_line}-{span.end_line}\n{span.snippet}\n"  # type: ignore[attr-defined]


def test_context_respects_exact_budget_and_hash(tmp_path: Path) -> None:
    (tmp_path / "calc.py").write_text(
        "def calculate_total(items):\n    return sum(items)\n\n"
        "def apply_discount(total, pct):\n    return total * (1 - pct)\n",
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        "from calc import calculate_total\n\n"
        "def checkout(order):\n    return calculate_total(order.items)\n",
        encoding="utf-8",
    )
    (tmp_path / "driver.py").write_text(
        "from main import checkout\n\ndef run(order):\n    return checkout(order)\n",
        encoding="utf-8",
    )
    build_index(tmp_path)
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        result = assemble_context(store, tmp_path, "calculate_total checkout", budget=600)
        assert result.stale is False and result.index_status == "FRESH"
        assert result.spans and result.tokens_used <= 600
        assert result.tokens_used == sum(count_tokens(_format(s)) for s in result.spans)
        assert all(s.sha256 for s in result.spans)
        assert any(s.reason.startswith("graph_") for s in result.spans)


def test_symbol_chunks_align_and_cover_all_lines() -> None:
    source = (
        "import os\n\n"
        "class Widget:\n"
        "    def run(self):\n"
        "        return os.getpid()\n\n"
        "    def stop(self):\n"
        "        return None\n"
    )
    declarations = PythonAdapter().parse(source.encode()).declarations
    chunks = chunk_symbols(source, declarations)
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 3), (4, 5), (7, 8)]
    lines = source.splitlines()
    covered = {
        line_no for chunk in chunks for line_no in range(chunk.start_line, chunk.end_line + 1)
    }
    assert {i for i, line in enumerate(lines, 1) if line.strip()} <= covered
    for decl in declarations:
        if decl.kind == "method":
            assert any(
                c.start_line <= decl.start_line and decl.end_line <= c.end_line for c in chunks
            )
    for first, second in zip(chunks, chunks[1:], strict=False):
        assert first.end_line < second.start_line


def test_symbol_name_candidate_covers_full_definition(tmp_path: Path) -> None:
    (tmp_path / "widget.py").write_text(
        "class Widget:\n"
        "    def run(self):\n"
        "        return 1\n\n"
        "    def stop(self):\n"
        "        return 2\n",
        encoding="utf-8",
    )
    build_index(tmp_path)
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        result = assemble_context(store, tmp_path, "Widget", budget=600)
        assert result.spans and result.spans[0].reason == "symbol_name"
        assert (result.spans[0].start_line, result.spans[0].end_line) == (1, 6)


def test_stale_evidence_is_excluded(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    build_index(tmp_path)
    (tmp_path / "a.py").write_text("def alpha():\n    return 999\n", encoding="utf-8")
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        result = assemble_context(store, tmp_path, "alpha")
        assert result.stale is True
        assert result.spans == ()
