from __future__ import annotations

import hashlib
from pathlib import Path

from repoevidence.bench.baselines import (
    BM25Baseline,
    LexicalGraphBaseline,
    dedup_and_assemble,
    expand_query,
)
from repoevidence.bench.metrics import ReturnedSpan
from repoevidence.bench.tokenizer import count_tokens


def test_expand_query_splits_identifiers_and_drops_stopwords() -> None:
    tokens = expand_query("where does HMACAlgorithm.get_signature verify the signature")
    assert "hmac" in tokens
    assert "algorithm" in tokens
    assert "signature" in tokens
    assert "where" not in tokens
    assert "the" not in tokens


def test_dedup_and_exact_budget(tmp_path: Path) -> None:
    target = tmp_path / "a.py"
    target.write_text("hello = 1\n" * 20, encoding="utf-8")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    text = target.read_text(encoding="utf-8")
    candidates = [
        (
            ReturnedSpan("a.py", 1, 10, digest, 3.0, "bm25"),
            "\n".join(text.splitlines()[:10]),
        ),
        (ReturnedSpan("a.py", 5, 14, digest, 2.0, "bm25"), text),
        (ReturnedSpan("a.py", 15, 20, digest, 1.0, "bm25"), "\n".join(text.splitlines()[14:])),
    ]
    spans, used = dedup_and_assemble(candidates, budget=500)
    assert len(spans) == 2  # overlapping second candidate dropped
    expected = sum(
        count_tokens(f"{s.path}:{s.start_line}-{s.end_line}\n" + t + "\n")
        for s, t in (candidates[0], candidates[2])
    )
    assert used == expected
    assert used <= 500


def test_baselines_retrieve_hashed_spans(tmp_path: Path) -> None:
    src = tmp_path / "signer.py"
    src.write_text(
        "class HMACAlgorithm:\n    def get_signature(self, key, value):\n        return value\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    for cls in (BM25Baseline, LexicalGraphBaseline):
        baseline = cls(tmp_path, (".py",))
        try:
            spans, tokens = baseline.retrieve("HMACAlgorithm.get_signature")
            assert tokens <= 1200
            assert spans
            assert all(s.sha256 == digest and s.path == "signer.py" for s in spans)
        finally:
            baseline.close()


def test_import_graph_resolves_relative_python_import(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("from .helper_mod import helper\n", encoding="utf-8")
    (tmp_path / "helper_mod.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    baseline = LexicalGraphBaseline(tmp_path, (".py",))
    try:
        assert "helper_mod.py" in baseline.imports["a.py"]
        assert "a.py" in baseline.reverse["helper_mod.py"]
    finally:
        baseline.close()
