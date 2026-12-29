from __future__ import annotations

from repoevidence.parse.languages.go import GoAdapter
from repoevidence.parse.languages.registry import adapter_for
from repoevidence.parse.languages.rust import RustAdapter

GO_SAMPLE = b"""package main
import (
  "fmt"
  "github.com/cli/cli/v2/pkg/cmd/root"
)
type Runner struct { Name string }
func (r *Runner) Run(args []string) error {
  fmt.Println(args)
  return root.NewCmd().Execute()
}
func helper() {}
"""

RUST_SAMPLE = b"""use std::collections::HashMap;

struct Cache { map: HashMap<String, i32> }

impl Cache {
    fn get(&self, key: &str) -> Option<i32> {
        self.map.get(key).copied()
    }
}

fn main() {
    let mut cache = Cache { map: HashMap::new() };
    cache.get("a");
}
"""


def test_go_adapter_extracts_declarations_imports_and_method_receivers() -> None:
    parsed = GoAdapter().parse(GO_SAMPLE)
    assert "Runner" in [d.qualified_name for d in parsed.declarations]
    assert "Runner.Run" in [d.qualified_name for d in parsed.declarations]
    assert "helper" in [d.qualified_name for d in parsed.declarations]
    assert any(
        i.module_alias == "root" and i.module.endswith("pkg.cmd.root") for i in parsed.imports
    )
    assert "Println" in {c.callee for c in parsed.calls}
    assert "Execute" in {c.callee for c in parsed.calls}


def test_rust_adapter_extracts_declarations_imports_and_calls() -> None:
    parsed = RustAdapter().parse(RUST_SAMPLE)
    names = [d.qualified_name for d in parsed.declarations]
    assert "Cache" in names and "Cache.get" in names and "main" in names
    assert any("std.collections.HashMap" in i.module for i in parsed.imports)
    assert "get" in {c.callee for c in parsed.calls}


def test_registry_maps_go_and_rust() -> None:
    assert isinstance(adapter_for("cmd/root/root.go"), GoAdapter)
    assert isinstance(adapter_for("src/lib.rs"), RustAdapter)
