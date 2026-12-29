"""Extension-to-language adapter registry for polyglot indexing."""

from __future__ import annotations

from repoevidence.parse.languages.go import GoAdapter
from repoevidence.parse.languages.python import PythonAdapter
from repoevidence.parse.languages.rust import RustAdapter
from repoevidence.parse.languages.typescript import Grammar, TypeScriptAdapter
from repoevidence.parse.syntactic import LanguageAdapter

_JS_EXTENSIONS = frozenset({".js", ".jsx", ".mjs", ".cjs"})
_TS_EXTENSIONS = frozenset({".ts", ".mts", ".cts"})


def adapter_for(path: str) -> LanguageAdapter | None:
    """Return the tree-sitter adapter for a relative source path, or None if unsupported."""
    normalized = path.replace("\\", "/").lower()
    if normalized.endswith(".py"):
        return PythonAdapter()
    if normalized.endswith(".tsx"):
        return TypeScriptAdapter("tsx")
    if normalized.endswith(tuple(_TS_EXTENSIONS)) or normalized.endswith(".d.ts"):
        return TypeScriptAdapter("typescript")
    if normalized.endswith(tuple(_JS_EXTENSIONS)):
        return TypeScriptAdapter("javascript")
    if normalized.endswith(".go"):
        return GoAdapter()
    if normalized.endswith(".rs"):
        return RustAdapter()
    return None


__all__ = ["Grammar", "adapter_for"]
