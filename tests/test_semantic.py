from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from repoevidence.semantic.provider import LspCache, LspProvider, SyntacticProvider
from repoevidence.store.index import IndexStore

FAKE_LSP = """import json, sys
def read():
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line: raise SystemExit
        s = line.decode('ascii').strip()
        if not s: break
        k, _, v = s.partition(':')
        headers[k.strip().lower()] = v.strip()
    return json.loads(sys.stdin.buffer.read(int(headers['content-length'])))
def send(obj):
    body = json.dumps(obj).encode()
    sys.stdout.buffer.write(f'Content-Length: {len(body)}\\r\\n\\r\\n'.encode() + body)
    sys.stdout.buffer.flush()
while True:
    msg = read()
    if 'id' not in msg: continue
    method = msg['method']
    if method == 'initialize':
        send({'jsonrpc': '2.0', 'id': msg['id'], 'result': {'capabilities': {}}})
    elif method == 'textDocument/definition':
        uri = msg['params']['textDocument']['uri']
        send({'jsonrpc': '2.0', 'id': msg['id'], 'result': [
            {'uri': uri, 'range': {'start': {'line': 0, 'character': 0}}}
        ]})
"""


def test_syntactic_provider_returns_indexed_declaration(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
    from repoevidence.graph.builder import build_index

    build_index(tmp_path)
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        provider = SyntacticProvider(store)
        assert provider.status() == "syntactic"
        hits = provider.resolve("alpha")
        assert hits and hits[0].path == "a.py" and hits[0].source == "syntactic"


def test_lsp_provider_unavailable_falls_back_cleanly(tmp_path: Path, monkeypatch: object) -> None:
    import shutil

    monkeypatch.setattr(shutil, "which", lambda _name: None)  # type: ignore[attr-defined]
    with LspProvider(tmp_path) as provider:
        assert provider.status() == "unavailable"
        assert provider.definition("a.py", "0" * 64, 1, 0) is None


def test_semantic_index_emits_only_type_resolved_call_edges(tmp_path: Path) -> None:
    from repoevidence.config import index_path
    from repoevidence.graph.builder import build_index
    from repoevidence.store.index import IndexStore

    (tmp_path / "a.py").write_text(
        "def alpha():\n    return 1\n\ndef beta():\n    return alpha()\n", encoding="utf-8"
    )
    script = tmp_path / "fake-lsp.py"
    script.write_text(FAKE_LSP, encoding="utf-8")
    build_index(tmp_path, semantic=True, lsp_binary=[sys.executable, str(script)])
    with IndexStore(index_path(tmp_path)) as store:
        calls = [e for e in store.iter_edges() if e.kind == "calls"]
        assert calls and all(e.provenance == "type_resolved" for e in calls)
        assert store.get_meta("lsp_status") == "lsp"


def test_lsp_provider_resolves_and_caches(tmp_path: Path) -> None:
    script = tmp_path / "fake-lsp.py"
    script.write_text(FAKE_LSP, encoding="utf-8")
    source = tmp_path / "a.py"
    source.write_text("def alpha():\n    return 1\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with LspProvider(tmp_path, binary=[sys.executable, str(script)]) as provider:
        assert provider.status() == "lsp"
        first = provider.definition("a.py", digest, 2, 4)
        assert first and first[0].source == "lsp" and first[0].sha256 == digest
        assert LspCache.key(digest, 2, 4, "textDocument/definition")
