from __future__ import annotations

import hashlib
from pathlib import Path

from repoevidence.graph.builder import build_index
from repoevidence.graph.catalog import Catalog, module_of
from repoevidence.graph.identity import symbol_id
from repoevidence.graph.resolve import Resolver
from repoevidence.parse.discovery import read_discovered
from repoevidence.parse.languages.python import PythonAdapter
from repoevidence.store.freshness import check_freshness
from repoevidence.store.index import IndexStore


def test_module_of() -> None:
    assert module_of("src/pkg/mod.py") == "pkg.mod"
    assert module_of("src/pkg/__init__.py") == "pkg"
    assert module_of("a.py") == "a"


def test_symbol_id_stable() -> None:
    assert symbol_id("repo", "pkg.f", 0) == symbol_id("repo", "pkg.f", 0)
    assert symbol_id("repo", "pkg.f", 0) != symbol_id("repo", "pkg.f", 1)


def test_python_adapter_extracts_declarations_imports_calls_bases() -> None:
    src = b"""from .base import Helper as H

class Child(Helper):
    @classmethod
    def build(cls, x):
        from .local import hidden
        return H.help(x) + cls.make(x) + len(x)

    @staticmethod
    def make(x):
        return x
"""
    parsed = PythonAdapter().parse(src)
    assert [d.qualified_name for d in parsed.declarations] == ["Child", "Child.build", "Child.make"]
    assert parsed.declarations[1].is_classmethod is True
    assert parsed.imports[0].module == "base" and parsed.imports[0].level == 1
    assert parsed.imports[1].local_scope is True
    assert parsed.class_bases[0].bases == ("Helper",)
    assert {c.callee for c in parsed.calls} == {"help", "make", "len"}


def test_resolver_edges_and_uncertainty(tmp_path: Path) -> None:
    (tmp_path / "base.py").write_text(
        "class Base:\n    def help(self, x):\n        return x\n", encoding="utf-8"
    )
    (tmp_path / "child.py").write_text(
        "from .base import Base\n\n"
        "class Child(Base):\n"
        "    def run(self):\n"
        "        return Base().help(self) + missing_fn() + len([])\n",
        encoding="utf-8",
    )
    parsed = {
        d.source.path: (d.source, PythonAdapter().parse(d.content))
        for d in read_discovered(tmp_path)
    }
    catalog = Catalog.build("repoid", parsed)
    resolver = Resolver(catalog)
    data = resolver.resolve_file("child.py", *parsed["child.py"])

    names = {s.qualified_name: s.id for s in data.symbols}
    targets = {(e.kind, catalog.by_id[e.dst_id].qualified_name) for e in data.edges}
    assert ("imports", "base.Base") in targets
    assert ("inherits", "base.Base") in targets
    assert ("calls", "base.Base.help") in targets
    assert all(e.provenance == "syntactic" for e in data.edges)
    assert any(o.reason == "builtin_call" and o.state == "external" for o in data.observations)
    assert any(o.reason == "unknown_callee" and o.state == "unresolved" for o in data.observations)
    assert "child.Child.run" in names


def test_full_index_is_fresh_and_detects_edits(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    report = build_index(tmp_path)
    assert report.files == 1 and report.symbols == 2  # function + module
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        assert check_freshness(store, str(tmp_path)).state == "FRESH"
    (tmp_path / "a.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        stale = check_freshness(store, str(tmp_path))
        assert stale.state == "STALE" and stale.stale_files == ("a.py",)
        assert (
            hashlib.sha256((tmp_path / "a.py").read_bytes()).hexdigest()
            != list(store.iter_files())[0].sha256
        )
