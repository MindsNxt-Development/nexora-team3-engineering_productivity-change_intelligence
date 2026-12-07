"""Syntactic symbol extraction — no call/reference resolution."""

from __future__ import annotations

import ast

from app.change_intelligence.analysis.python_parser import ParsedPythonFile
from app.change_intelligence.schemas.impact import CodeSymbol, SymbolKind


def _expr_text(node: ast.AST, source: str) -> str:
    segment = ast.get_source_segment(source, node)
    if segment is not None:
        return segment
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_expr_text(node.value, source)}.{node.attr}"
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover
        return node.__class__.__name__


def _decorator_names(decorators: list[ast.AST], source: str) -> list[str]:
    return [_expr_text(node, source) for node in decorators]


def _symbol_id(*, revision: str, module_id: str, qualname: str) -> str:
    return f"sym:{revision}:{module_id}:{qualname}"


def _classify_function(
    *,
    decorators: list[str],
    nested_in_class: bool,
    nested_in_function: bool,
    is_async: bool,
) -> SymbolKind:
    decorator_set = {item.split("(")[0].strip() for item in decorators}
    # Nested functions (including those inside methods) take precedence over
    # method classification — decorator-based method kinds apply only to
    # direct class body definitions.
    if nested_in_function:
        return SymbolKind.NESTED_FUNCTION
    if nested_in_class:
        if "staticmethod" in decorator_set:
            return SymbolKind.STATIC_METHOD
        if "classmethod" in decorator_set:
            return SymbolKind.CLASS_METHOD
        return SymbolKind.METHOD
    if is_async:
        return SymbolKind.ASYNC_FUNCTION
    return SymbolKind.FUNCTION


class _SymbolVisitor(ast.NodeVisitor):
    def __init__(
        self,
        *,
        path: str,
        module_id: str,
        revision: str,
        source: str,
    ) -> None:
        self.path = path
        self.module_id = module_id
        self.revision = revision
        self.source = source
        self.symbols: list[CodeSymbol] = []
        self._class_stack: list[str] = []
        self._function_stack: list[str] = []
        self._seen_ids: set[str] = set()

    def _qualname(self, name: str) -> str:
        parts = [*self._class_stack, *self._function_stack, name]
        return ".".join(parts)

    def _parent_id(self) -> str | None:
        if not self._class_stack and not self._function_stack:
            return None
        parts = [*self._class_stack, *self._function_stack]
        return _symbol_id(
            revision=self.revision,
            module_id=self.module_id,
            qualname=".".join(parts),
        )

    def _add_symbol(self, symbol: CodeSymbol) -> None:
        if symbol.symbol_id in self._seen_ids:
            # Extremely rare duplicate qualname; qualify with line.
            symbol = symbol.model_copy(
                update={
                    "symbol_id": f"{symbol.symbol_id}:L{symbol.start_line or 0}",
                }
            )
        self._seen_ids.add(symbol.symbol_id)
        self.symbols.append(symbol)

    def _visit_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
        *,
        is_async: bool,
    ) -> None:
        decorators = _decorator_names(list(node.decorator_list), self.source)
        kind = _classify_function(
            decorators=decorators,
            nested_in_class=bool(self._class_stack),
            nested_in_function=bool(self._function_stack),
            is_async=is_async,
        )
        qualname = self._qualname(node.name)
        symbol = CodeSymbol(
            symbol_id=_symbol_id(
                revision=self.revision,
                module_id=self.module_id,
                qualname=qualname,
            ),
            file_path=self.path,
            name=node.name,
            qualname=qualname,
            kind=kind,
            start_line=getattr(node, "lineno", None),
            end_line=getattr(node, "end_lineno", None),
            revision=self.revision,
            module_id=self.module_id,
            parent_symbol_id=self._parent_id(),
            start_col=getattr(node, "col_offset", None),
            end_col=getattr(node, "end_col_offset", None),
            decorators=decorators,
            base_expressions=[],
        )
        self._add_symbol(symbol)
        self._function_stack.append(node.name)
        self.generic_visit(node)
        self._function_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node, is_async=True)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        decorators = _decorator_names(list(node.decorator_list), self.source)
        bases = [_expr_text(base, self.source) for base in node.bases]
        nested = bool(self._class_stack) or bool(self._function_stack)
        kind = SymbolKind.NESTED_CLASS if nested else SymbolKind.CLASS
        qualname = self._qualname(node.name)
        symbol = CodeSymbol(
            symbol_id=_symbol_id(
                revision=self.revision,
                module_id=self.module_id,
                qualname=qualname,
            ),
            file_path=self.path,
            name=node.name,
            qualname=qualname,
            kind=kind,
            start_line=getattr(node, "lineno", None),
            end_line=getattr(node, "end_lineno", None),
            revision=self.revision,
            module_id=self.module_id,
            parent_symbol_id=self._parent_id(),
            start_col=getattr(node, "col_offset", None),
            end_col=getattr(node, "end_col_offset", None),
            decorators=decorators,
            base_expressions=bases,
        )
        self._add_symbol(symbol)
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()


def extract_symbols(
    parsed: ParsedPythonFile,
    *,
    module_id: str,
) -> list[CodeSymbol]:
    visitor = _SymbolVisitor(
        path=parsed.path,
        module_id=module_id,
        revision=parsed.revision,
        source=parsed.source,
    )
    visitor.visit(parsed.tree)
    return sorted(
        visitor.symbols,
        key=lambda item: (
            item.start_line or 0,
            item.start_col or 0,
            item.qualname or item.name,
        ),
    )
