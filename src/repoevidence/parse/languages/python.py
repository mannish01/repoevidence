"""Python tree-sitter adapter: declarations, imports, call sites, class bases."""

from __future__ import annotations

import hashlib

import tree_sitter
import tree_sitter_python

from repoevidence.graph.model import SymbolKind
from repoevidence.parse.syntactic import (
    CallSite,
    ClassBases,
    Declaration,
    ImportRef,
    LanguageAdapter,
    ParsedFile,
)


def _text(source: bytes, node: tree_sitter.Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


class PythonAdapter(LanguageAdapter):
    language = "python"

    def __init__(self) -> None:
        self.parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_python.language()))

    def parse(self, source: bytes) -> ParsedFile:
        tree = self.parser.parse(source)
        result = ParsedFile(source_text=source.decode("utf-8", errors="replace"))
        self._walk(
            node=tree.root_node,
            source=source,
            result=result,
            scope=(),
            direct_class=None,
            in_function=False,
            path=(),
            decorators=(),
        )
        return result

    def _walk(
        self,
        node: tree_sitter.Node,
        source: bytes,
        result: ParsedFile,
        scope: tuple[str, ...],
        direct_class: str | None,
        in_function: bool,
        path: tuple[int, ...],
        decorators: tuple[str, ...],
    ) -> None:
        kind = node.type
        if kind == "decorated_definition":
            dec_texts = tuple(
                _text(source, child) for child in node.children if child.type == "decorator"
            )
            for index, child in enumerate(node.children):
                if child.type in {"function_definition", "class_definition"}:
                    self._walk(
                        child,
                        source,
                        result,
                        scope,
                        direct_class,
                        in_function,
                        path + (index,),
                        dec_texts,
                    )
            return

        if kind in {"function_definition", "class_definition"}:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source, name_node)
                qualified = ".".join((*scope, name))
                sym_kind: SymbolKind = (
                    "class"
                    if kind == "class_definition"
                    else "method"
                    if direct_class is not None
                    else "function"
                )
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
                        node_path=".".join(str(i) for i in path),
                        signature_hash=sig_hash,
                        enclosing_class=direct_class if sym_kind == "method" else None,
                        is_classmethod="@classmethod" in decorators,
                        is_staticmethod="@staticmethod" in decorators,
                    )
                )
                if kind == "class_definition":
                    bases = self._bases(node, source)
                    if bases:
                        result.class_bases.append(
                            ClassBases(
                                class_name=qualified,
                                bases=tuple(bases),
                                start_line=node.start_point.row + 1,
                                start_byte=node.start_byte,
                            )
                        )
                    child_scope = (*scope, name)
                    child_class: str | None = qualified
                else:
                    child_scope = (*scope, name)
                    child_class = None if sym_kind == "function" else direct_class

                for index, child in enumerate(node.children):
                    if child.type == "block":
                        self._walk(
                            child,
                            source,
                            result,
                            child_scope,
                            child_class,
                            True,
                            path + (index,),
                            (),
                        )
                return

        if kind == "import_statement":
            result.imports.append(self._parse_import_statement(node, source, in_function))
            return

        if kind == "import_from_statement":
            result.imports.append(self._parse_import_from(node, source, in_function))
            return

        if kind == "call":
            func = node.child_by_field_name("function")
            if func is not None:
                expression = _text(source, func)
                ident_node: tree_sitter.Node | None = None
                if func.type == "attribute":
                    attr = func.child_by_field_name("attribute")
                    obj = func.child_by_field_name("object")
                    callee = _text(source, attr) if attr is not None else expression
                    receiver = _text(source, obj) if obj is not None else None
                    ident_node = attr
                elif func.type == "identifier":
                    callee, receiver = expression, None
                    ident_node = func
                else:
                    callee, receiver = "", None
                if callee:
                    column = ident_node.start_point.column if ident_node is not None else 0
                    result.calls.append(
                        CallSite(
                            expression=expression,
                            callee=callee,
                            receiver=receiver,
                            start_line=node.start_point.row + 1,
                            end_line=node.end_point.row + 1,
                            start_byte=node.start_byte,
                            enclosing_symbol=".".join(scope) if scope else None,
                            enclosing_class=direct_class,
                            column=column,
                        )
                    )

        for index, child in enumerate(node.children):
            self._walk(
                child,
                source,
                result,
                scope,
                direct_class,
                in_function,
                path + (index,),
                (),
            )

    @staticmethod
    def _bases(node: tree_sitter.Node, source: bytes) -> list[str]:
        for child in node.children:
            if child.type == "argument_list":
                return [
                    _text(source, item)
                    for item in child.children
                    if item.type in {"identifier", "attribute", "call"}
                ]
        return []

    @staticmethod
    def _parse_import_statement(
        node: tree_sitter.Node, source: bytes, in_function: bool
    ) -> ImportRef:
        names: list[tuple[str, str]] = []
        for child in node.named_children:
            if child.type == "aliased_import":
                original = child.child_by_field_name("name")
                alias = child.child_by_field_name("alias")
                if original is not None:
                    orig = _text(source, original)
                    names.append(
                        (_text(source, alias) if alias is not None else orig.split(".")[0], orig)
                    )
            elif child.type == "dotted_name":
                dotted = _text(source, child)
                names.append((dotted.split(".")[0], dotted))
        return ImportRef(
            "", tuple(names), 0, node.start_point.row + 1, node.start_byte, in_function
        )

    @staticmethod
    def _parse_import_from(node: tree_sitter.Node, source: bytes, in_function: bool) -> ImportRef:
        module_node = node.child_by_field_name("module_name")
        raw_module = _text(source, module_node) if module_node is not None else ""
        level = len(raw_module) - len(raw_module.lstrip("."))
        module = raw_module.lstrip(".")
        import_kw = next((c for c in node.children if c.type == "import"), None)
        start_byte = import_kw.end_byte if import_kw is not None else node.start_byte
        names: list[tuple[str, str]] = []
        for child in node.named_children:
            if child.start_byte < start_byte:
                continue
            if child.type == "aliased_import":
                original = child.child_by_field_name("name")
                alias = child.child_by_field_name("alias")
                if original is not None:
                    orig = _text(source, original)
                    names.append((_text(source, alias) if alias is not None else orig, orig))
            elif child.type == "dotted_name":
                dotted = _text(source, child)
                names.append((dotted, dotted))
        return ImportRef(
            module, tuple(names), level, node.start_point.row + 1, node.start_byte, in_function
        )
