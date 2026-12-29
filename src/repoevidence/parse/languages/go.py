"""Tree-sitter Go adapter: declarations, imports, calls and method receivers."""

from __future__ import annotations

import hashlib

import tree_sitter
import tree_sitter_go

from repoevidence.graph.model import SymbolKind
from repoevidence.parse.syntactic import (
    CallSite,
    Declaration,
    ImportRef,
    LanguageAdapter,
    ParsedFile,
)

_LANGUAGE = tree_sitter.Language(tree_sitter_go.language())


def _text(source: bytes, node: tree_sitter.Node) -> str:
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


class GoAdapter(LanguageAdapter):
    language = "go"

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
        node_path: tuple[int, ...],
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
                node_path=".".join(str(i) for i in node_path),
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
        node_path: tuple[int, ...],
    ) -> None:
        kind = node.type
        line = node.start_point.row + 1

        if kind == "import_declaration":
            for child in node.named_children:
                if child.type == "import_spec_list":
                    specs = [c for c in child.named_children if c.type == "import_spec"]
                elif child.type == "import_spec":
                    specs = [child]
                else:
                    continue
                for spec in specs:
                    path_node = spec.child_by_field_name("path")
                    if path_node is None:
                        continue
                    raw_path = _text(source, path_node).strip('`"')
                    alias = spec.child_by_field_name("name")
                    bound = (
                        _text(source, alias) if alias is not None else raw_path.rsplit("/", 1)[-1]
                    )
                    result.imports.append(
                        ImportRef(
                            module=raw_path.replace("/", "."),
                            names=(),
                            level=0,
                            start_line=line,
                            start_byte=node.start_byte,
                            local_scope=False,
                            module_alias=bound,
                        )
                    )
            return

        if kind == "type_spec":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                self._declare(
                    source, node, _text(source, name_node), "class", scope, node_path, result
                )
                child_scope = (*scope, _text(source, name_node))
                for i, child in enumerate(node.children):
                    self._walk(
                        child, source, result, child_scope, child_scope[-1], node_path + (i,)
                    )
                return

        if kind in {"function_declaration", "method_declaration"}:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(source, name_node)
                receiver_type = (
                    self._receiver_type(node, source) if kind == "method_declaration" else None
                )
                sym_kind: SymbolKind = "method" if receiver_type is not None else "function"
                child_scope = (*scope, receiver_type, name) if receiver_type else (*scope, name)
                self._declare(source, node, name, sym_kind, child_scope[:-1], node_path, result)
                for i, child in enumerate(node.children):
                    self._walk(
                        child,
                        source,
                        result,
                        child_scope,
                        receiver_type if receiver_type else enclosing_class,
                        node_path + (i,),
                    )
                return

        if kind == "call_expression":
            func = node.child_by_field_name("function")
            if func is not None:
                expression = _text(source, func)
                if func.type == "selector_expression":
                    field = func.child_by_field_name("field")
                    operand = func.child_by_field_name("operand")
                    callee = _text(source, field) if field is not None else expression
                    receiver = _text(source, operand) if operand is not None else None
                elif func.type == "identifier":
                    callee, receiver = expression, None
                else:
                    callee, receiver = "", None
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
            self._walk(child, source, result, scope, enclosing_class, node_path + (i,))

    @staticmethod
    def _receiver_type(node: tree_sitter.Node, source: bytes) -> str | None:
        receiver = node.child_by_field_name("receiver")
        if receiver is None:
            return None
        param = next(
            (c for c in receiver.named_children if c.type == "parameter_declaration"), None
        )
        if param is None:
            return None
        type_node = param.child_by_field_name("type")
        if type_node is None:
            return None
        if type_node.type == "pointer_type":
            return _text(source, type_node).lstrip("*")
        return _text(source, type_node)
