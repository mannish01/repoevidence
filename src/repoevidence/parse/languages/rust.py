"""Tree-sitter Rust adapter: declarations, use imports and calls."""

from __future__ import annotations

import hashlib

import tree_sitter
import tree_sitter_rust

from repoevidence.graph.model import SymbolKind
from repoevidence.parse.syntactic import (
    CallSite,
    Declaration,
    ImportRef,
    LanguageAdapter,
    ParsedFile,
)

_LANGUAGE = tree_sitter.Language(tree_sitter_rust.language())


def _text(source: bytes, node: tree_sitter.Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


class RustAdapter(LanguageAdapter):
    language = "rust"

    def __init__(self) -> None:
        self.parser = tree_sitter.Parser(_LANGUAGE)

    def parse(self, source: bytes) -> ParsedFile:
        result = ParsedFile(source_text=source.decode("utf-8", errors="replace"))
        tree = self.parser.parse(source)
        self._walk(tree.root_node, source, result, (), None, ())
        return result

    def _declare(
        self,
        source: bytes,
        node: tree_sitter.Node,
        name: str,
        kind: SymbolKind,
        scope: tuple[str, ...],
        path: tuple[int, ...],
        result: ParsedFile,
    ) -> None:
        body = node.child_by_field_name("body")
        sig_end = body.start_byte if body is not None else node.end_byte
        result.declarations.append(
            Declaration(
                qualified_name=".".join((*scope, name)),
                kind=kind,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
                start_byte=node.start_byte,
                end_byte=node.end_byte,
                node_path=".".join(str(i) for i in path),
                signature_hash=hashlib.sha256(source[node.start_byte : sig_end]).hexdigest()[:16],
                enclosing_class=scope[-1] if kind == "method" and scope else None,
            )
        )

    def _walk(
        self,
        node: tree_sitter.Node,
        source: bytes,
        result: ParsedFile,
        scope: tuple[str, ...],
        enclosing_class: str | None,
        path: tuple[int, ...],
    ) -> None:
        kind = node.type
        line = node.start_point.row + 1

        if kind == "use_declaration":
            argument = node.child_by_field_name("argument")
            if argument is not None:
                raw = _text(source, argument).rstrip(";").strip()
                leaf = raw.rsplit("::", 1)[-1].replace("{", "").replace("}", "").strip()
                result.imports.append(
                    ImportRef(
                        module=raw.replace("::", "."),
                        names=((leaf, leaf),) if "*" not in leaf else (),
                        level=0,
                        start_line=line,
                        start_byte=node.start_byte,
                        local_scope=False,
                    )
                )
            return

        if kind in {"function_item", "function_signature_item"}:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                self._declare(
                    source,
                    node,
                    _text(source, name_node),
                    "method" if enclosing_class else "function",
                    scope,
                    path,
                    result,
                )
                inner_scope = (*scope, _text(source, name_node))
                for i, child in enumerate(node.children):
                    self._walk(child, source, result, inner_scope, enclosing_class, path + (i,))
                return

        if kind in {"struct_item", "enum_item", "trait_item", "type_item"}:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source, name_node)
                self._declare(source, node, name, "class", scope, path, result)
                inner_scope = (*scope, name)
                for i, child in enumerate(node.children):
                    self._walk(child, source, result, inner_scope, name, path + (i,))
                return

        if kind == "impl_item":
            type_node = node.child_by_field_name("type")
            name = _text(source, type_node) if type_node is not None else ""
            inner_scope = (*scope, name) if name else scope
            for i, child in enumerate(node.children):
                self._walk(child, source, result, inner_scope, name or enclosing_class, path + (i,))
            return

        if kind in {"call_expression", "macro_invocation"}:
            func = node.child_by_field_name("function") or node.child_by_field_name("macro")
            if func is not None:
                expression = _text(source, func)
                if func.type == "scoped_identifier":
                    name_node = func.child_by_field_name("name")
                    callee = _text(source, name_node) if name_node is not None else expression
                    receiver = expression.removesuffix("::" + callee).rstrip(":") or None
                elif func.type == "field_expression":
                    field = func.child_by_field_name("field")
                    callee = _text(source, field) if field is not None else expression
                    value = func.child_by_field_name("value")
                    receiver = _text(source, value) if value is not None else None
                else:
                    callee, receiver = expression, None
                if callee:
                    result.calls.append(
                        CallSite(
                            expression=expression,
                            callee=callee,
                            receiver=receiver,
                            start_line=line,
                            end_line=node.end_point.row + 1,
                            start_byte=node.start_byte,
                            enclosing_symbol=".".join(scope) if scope else None,
                            enclosing_class=enclosing_class,
                        )
                    )

        for i, child in enumerate(node.children):
            self._walk(child, source, result, scope, enclosing_class, path + (i,))
