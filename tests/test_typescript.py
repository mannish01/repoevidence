from __future__ import annotations

from pathlib import Path

from repoevidence.graph.builder import build_index
from repoevidence.graph.catalog import module_of
from repoevidence.graph.incremental import update_index
from repoevidence.parse.languages.registry import adapter_for
from repoevidence.parse.languages.typescript import TypeScriptAdapter
from repoevidence.store.index import IndexStore

SAMPLE = b"""import { Foo, bar as baz } from './lib/foo'
const helper = (a) => a + 1
export class Service extends Base {
  async handle(req) {
    const dep = require('./dep')
    return baz(req) + helper(dep.value) + new Foo().run(req)
  }
}
export interface Options {
  retries: number
}
"""


def test_adapter_for_extensions() -> None:
    assert adapter_for("a.py").language == "python"
    assert adapter_for("a.ts").language == "typescript"
    assert adapter_for("a.d.ts").language == "typescript"
    assert adapter_for("a.tsx").grammar == "tsx"  # type: ignore[attr-defined]
    assert adapter_for("a.js").grammar == "javascript"  # type: ignore[attr-defined]
    assert adapter_for("README.md") is None
    assert module_of("types/route.d.ts") == "types.route.d"
    assert module_of("examples/simple.mjs") == "examples.simple.mjs"


def test_typescript_adapter_extracts_symbols_imports_calls_and_bases() -> None:
    parsed = TypeScriptAdapter().parse(SAMPLE)
    names = [d.qualified_name for d in parsed.declarations]
    assert "helper" in names and "Service" in names and "Service.handle" in names
    assert "Options" in names
    assert any(i.module == "lib.foo" and i.level == 1 for i in parsed.imports)
    assert any(i.module == "dep" and i.level == 1 for i in parsed.imports)
    assert parsed.class_bases[0].class_name == "Service"
    assert parsed.class_bases[0].bases == ("Base",)
    callees = {c.callee for c in parsed.calls}
    assert {"baz", "helper", "run"} <= callees


def test_js_incremental_parity(tmp_path: Path) -> None:
    (tmp_path / "base.js").write_text(
        "class Base {\n  help(x) {\n    return x\n  }\n}\n", encoding="utf-8"
    )
    (tmp_path / "child.js").write_text(
        "const { Base } = require('./base')\n"
        "class Child extends Base {\n"
        "  run(x) {\n    return new Base().help(x)\n  }\n}\n",
        encoding="utf-8",
    )
    build_index(tmp_path)
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        before = store.snapshot()
    (tmp_path / "base.js").write_text(
        "class Base {\n  assist(x) {\n    return x + 1\n  }\n}\n", encoding="utf-8"
    )
    update_index(tmp_path)
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        incremental = store.snapshot()
    build_index(tmp_path)
    with IndexStore(tmp_path / ".repoevidence" / "index.sqlite") as store:
        full = store.snapshot()
    assert incremental == full and before != incremental
