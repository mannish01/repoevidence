"""Tree-sitter TypeScript / JavaScript adapter: declarations, imports, calls, heritage."""

from __future__ import annotations

import hashlib
from typing import Literal

import tree_sitter
import tree_sitter_javascript
import tree_sitter_typescript

from repoevidence.graph.catalog import SOURCE_EXT_RE
from repoevidence.graph.model import SymbolKind
from repoevidence.parse.syntactic import (
    CallSite,
    ClassBases,
    Declaration,
    ImportRef,
    LanguageAdapter,
    ParsedFile,
)

Grammar = Literal["typescript", "tsx", "javascript"]

_LANGUAGES = {
    "typescript": tree_sitter.Language(tree_sitter_typescript.language_typescript()),
    "tsx": tree_sitter.Language(tree_sitter_typescript.language_tsx()),
    "javascript": tree_sitter.Language(tree_sitter_javascript.language()),
}


def _text(source: bytes, node: tree_sitter.Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _module_from_spec(spec: str, path: str) -> tuple[str, int]:
    """Convert a JS/TS import specifier into (dotted module, relative level)."""
    if not spec.startswith("."):
        return spec.replace("/", "."), 0
    parts = path.replace("\\", "/").split("/")[:-1]
    level = 0
    rest = spec
    while rest.startswith("../") or rest == "..":
        level += 1
        rest = rest[3:] if rest.startswith("../") else ""
    if rest.startswith("./"):
        level += 1
        rest = rest[2:]
    if level == 0:
        level = 1
    base = parts[: len(parts) - (level - 1)] if level > 1 else parts
    segments = [p for p in rest.split("/") if p and p != "."]
    if segments:
        last = segments[-1]
        tag = ""
        if last.endswith((".d.ts", ".d.mts", ".d.cts")):
            tag = ".d"
        elif last.endswith((".mjs", ".cjs", ".jsx", ".tsx")):
            tag = last[last.rfind(".") :]
        segments[-1] = SOURCE_EXT_RE.sub("", last) + tag
    module_parts = [*base, *segments]
    return ".".join(module_parts), level


def _import_ref(
    module_spec: str,
    names: tuple[tuple[str, str], ...],
    path: str,
    line: int,
    start_byte: int,
    in_function: bool,
) -> ImportRef:
    module, level = _module_from_spec(module_spec, path)
    return ImportRef(module, names, level, line, start_byte, in_function)


class TypeScriptAdapter(LanguageAdapter):
    language = "typescript"

    def __init__(self, grammar: Grammar = "typescript") -> None:
        self.grammar = grammar
        self.parser = tree_sitter.Parser(_LANGUAGES[grammar])

    def parse(self, source: bytes) -> ParsedFile:
        tree = self.parser.parse(source)
        result = ParsedFile(source_text=source.decode("utf-8", errors="replace"))
        self._walk(
            node=tree.root_node,
            source=source,
            result=result,
            path="",
            scope=(),
            direct_class=None,
            in_function=False,
            node_path=(),
        )
        return result

    def _declare(
        self,
        result: ParsedFile,
        source: bytes,
        node: tree_sitter.Node,
        name: str,
        sym_kind: SymbolKind,
        scope: tuple[str, ...],
        direct_class: str | None,
        node_path: tuple[int, ...],
    ) -> None:
        qualified = ".".join((*scope, name))
        body = node.child_by_field_name("body")
        sig_end = body.start_byte if body is not None else node.end_byte
        sig_hash = hashlib.sha256(source[node.start_byte : sig_end]).hexdigest()[:16]
        result.declarations.append(
            Declaration(
                qualified_name=qualified,
                kind=sym_kind,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                node_path=".".join(str(i) for i in node_path),
                signature_hash=sig_hash,
                enclosing_class=direct_class if sym_kind == "method" else None,
            )
        )

    def _walk(
        self,
        node: tree_sitter.Node,
        source: bytes,
        result: ParsedFile,
        path: str,
        scope: tuple[str, ...],
        direct_class: str | None,
        in_function: bool,
        node_path: tuple[int, ...],
    ) -> None:
        kind = node.type
        line = node.start_point.row + 1

        if kind == "import_statement":
            ref = self._parse_import(node, source, path, line, in_function)
            if ref is not None:
                result.imports.append(ref)
            return

        if kind == "export_statement":
            source_node = node.child_by_field_name("source")
            if source_node is not None and source_node.type == "string":
                spec = _text(source, source_node).strip("'\"`")
                names = self._exported_names(node, source)
                result.imports.append(
                    _import_ref(spec, names, path, line, node.start_byte, in_function)
                )
            for index, child in enumerate(node.named_children):
                if child is source_node:
                    continue
                self._walk(
                    child,
                    source,
                    result,
                    path,
                    scope,
                    direct_class,
                    in_function,
                    node_path + (index,),
                )
            return

        if kind in {
            "function_declaration",
            "generator_function_declaration",
            "class_declaration",
            "interface_declaration",
            "type_alias_declaration",
            "method_definition",
        }:
            name_node = node.child_by_field_name("name")
            if name_node is None and kind in {"class_declaration", "interface_declaration"}:
                name_node = next(
                    (c for c in node.named_children if c.type == "type_identifier"), None
                )
            if name_node is not None:
                name = _text(source, name_node).strip("'\"`")
                if kind in {"class_declaration", "interface_declaration"}:
                    sym_kind: SymbolKind = "class"
                elif kind == "type_alias_declaration":
                    sym_kind = "class"
                elif kind == "method_definition":
                    sym_kind = "method"
                else:
                    sym_kind = "method" if direct_class is not None else "function"
                self._declare(result, source, node, name, sym_kind, scope, direct_class, node_path)

                if kind in {"class_declaration", "interface_declaration"}:
                    child_scope = (*scope, name)
                    child_class: str | None = name
                    bases = self._class_bases(node, source)
                    if bases:
                        result.class_bases.append(
                            ClassBases(
                                class_name=".".join(child_scope),
                                bases=tuple(bases),
                                start_line=line,
                                start_byte=node.start_byte,
                            )
                        )
                else:
                    child_scope = (*scope, name)
                    child_class = direct_class if sym_kind == "method" else None

                for index, child in enumerate(node.children):
                    self._walk(
                        child,
                        source,
                        result,
                        path,
                        child_scope,
                        child_class,
                        True,
                        node_path + (index,),
                    )
                return

        if kind in {"lexical_declaration", "variable_declaration"}:
            for index, child in enumerate(node.named_children):
                if child.type != "variable_declarator":
                    continue
                name_node = child.child_by_field_name("name")
                value_node = child.child_by_field_name("value")
                require_spec = self._require_specifier(value_node, source)
                if require_spec is not None:
                    names = self._destructured_names(name_node, source)
                    result.imports.append(
                        _import_ref(require_spec, names, path, line, node.start_byte, in_function)
                    )
                    continue
                if (
                    name_node is not None
                    and value_node is not None
                    and value_node.type in {"arrow_function", "function_expression"}
                ):
                    name = _text(source, name_node)
                    sym_kind = "method" if direct_class is not None else "function"
                    self._declare(
                        result,
                        source,
                        child,
                        name,
                        sym_kind,
                        scope,
                        direct_class,
                        node_path + (index,),
                    )
                    child_scope = (*scope, name)
                    child_class = direct_class if sym_kind == "method" else None
                    for ci, sub in enumerate(value_node.children):
                        self._walk(
                            sub,
                            source,
                            result,
                            path,
                            child_scope,
                            child_class,
                            True,
                            node_path + (index, ci),
                        )

        if kind in {"call_expression", "new_expression"}:
            func = node.child_by_field_name("function") or node.child_by_field_name("constructor")
            if func is not None:
                expression = _text(source, func)
                if func.type == "member_expression":
                    prop = func.child_by_field_name("property")
                    obj = func.child_by_field_name("object")
                    callee = _text(source, prop) if prop is not None else expression
                    receiver = _text(source, obj) if obj is not None else None
                elif func.type == "identifier":
                    callee, receiver = expression, None
                else:
                    callee, receiver = "", None
                if expression == "require" or callee == "require":
                    args = node.child_by_field_name("arguments")
                    arg = (
                        args.named_children[0] if args is not None and args.named_children else None
                    )
                    if arg is not None and arg.type == "string":
                        result.imports.append(
                            _import_ref(
                                _text(source, arg).strip("'\"`"),
                                (),
                                path,
                                line,
                                node.start_byte,
                                in_function,
                            )
                        )
                elif callee:
                    result.calls.append(
                        CallSite(
                            expression=expression,
                            callee=callee,
                            receiver=receiver,
                            start_line=line,
                            end_line=node.end_point.row + 1,
                            start_byte=node.start_byte,
                            enclosing_symbol=".".join(scope) if scope else None,
                            enclosing_class=direct_class,
                        )
                    )

        for index, child in enumerate(node.children):
            self._walk(
                child, source, result, path, scope, direct_class, in_function, node_path + (index,)
            )

    @staticmethod
    def _require_specifier(value: tree_sitter.Node | None, source: bytes) -> str | None:
        if value is None or value.type != "call_expression":
            return None
        func = value.child_by_field_name("function")
        args = value.child_by_field_name("arguments")
        if func is None or _text(source, func) != "require":
            return None
        if args is None or not args.named_children or args.named_children[0].type != "string":
            return None
        return _text(source, args.named_children[0]).strip("'\"`")

    @staticmethod
    def _destructured_names(
        name_node: tree_sitter.Node | None, source: bytes
    ) -> tuple[tuple[str, str], ...]:
        if name_node is None or name_node.type != "object_pattern":
            return ()
        names: list[tuple[str, str]] = []
        for prop in name_node.named_children:
            if prop.type == "shorthand_property_identifier_pattern":
                names.append((_text(source, prop), _text(source, prop)))
            elif prop.type == "pair_pattern":
                key = prop.child_by_field_name("key")
                val = prop.child_by_field_name("value")
                if key is not None and val is not None:
                    names.append((_text(source, val), _text(source, key)))
        return tuple(names)

    @staticmethod
    def _exported_names(node: tree_sitter.Node, source: bytes) -> tuple[tuple[str, str], ...]:
        names: list[tuple[str, str]] = []
        clause = node.child_by_field_name("declaration")
        if clause is not None and clause.type == "export_specifiers":
            for spec in clause.named_children:
                if spec.type == "export_specifier":
                    orig = spec.child_by_field_name("name")
                    alias = spec.child_by_field_name("alias")
                    if orig is not None:
                        names.append(
                            (
                                _text(source, orig),
                                _text(source, alias) if alias else _text(source, orig),
                            )
                        )
        return tuple(names)

    @staticmethod
    def _parse_import(
        node: tree_sitter.Node, source: bytes, path: str, line: int, in_function: bool
    ) -> ImportRef | None:
        string_node = node.child_by_field_name("source")
        if string_node is None:
            string_node = next((c for c in node.named_children if c.type == "string"), None)
        if string_node is None:
            return None
        spec = _text(source, string_node).strip("'\"`")
        names: list[tuple[str, str]] = []
        clause = node.child_by_field_name("import_clause")
        if clause is not None:
            for child in clause.named_children:
                if child.type == "identifier":
                    names.append((_text(source, child), _text(source, child)))
                elif child.type == "namespace_import":
                    ident = next((c for c in child.named_children if c.type == "identifier"), None)
                    if ident is not None:
                        names.append((_text(source, ident), _text(source, ident)))
                elif child.type == "named_imports":
                    for spec_node in child.named_children:
                        if spec_node.type != "import_specifier":
                            continue
                        name_node = spec_node.child_by_field_name("name")
                        alias_node = spec_node.child_by_field_name("alias")
                        if name_node is not None:
                            original = _text(source, name_node)
                            names.append(
                                (_text(source, alias_node) if alias_node else original, original)
                            )
        return _import_ref(spec, tuple(names), path, line, node.start_byte, in_function)

    @staticmethod
    def _class_bases(node: tree_sitter.Node, source: bytes) -> list[str]:
        heritage = next((c for c in node.children if c.type == "class_heritage"), None)
        if heritage is None:
            return []
        bases: list[str] = []
        for clause in heritage.named_children:
            if clause.type == "extends_clause":
                value = clause.child_by_field_name("value")
                if value is not None:
                    bases.append(_text(source, value))
            elif clause.type == "implements_clause":
                for value in clause.named_children:
                    if value.type in {"type_identifier", "identifier", "member_expression"}:
                        bases.append(_text(source, value))
        return bases
