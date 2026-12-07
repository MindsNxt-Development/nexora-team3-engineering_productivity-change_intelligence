"""Syntactic import extraction — no resolution."""

from __future__ import annotations

import ast

from app.change_intelligence.analysis.python_parser import ParsedPythonFile
from app.change_intelligence.schemas.dependency_extraction import DynamicImportObservation
from app.change_intelligence.schemas.impact import ImportDeclarationKind, ImportDependency


def _expr_name(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _expr_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return None


def _statement_text(node: ast.AST, source: str) -> str | None:
    try:
        return ast.get_source_segment(source, node)
    except Exception:  # pragma: no cover
        return None


class _ImportVisitor(ast.NodeVisitor):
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
        self.imports: list[ImportDependency] = []
        self.dynamic: list[DynamicImportObservation] = []
        self._conditional_depth = 0
        self._type_checking_depth = 0
        self._function_depth = 0
        self._class_stack: list[str] = []
        self._function_stack: list[str] = []

    def _enclosing_symbol_id(self) -> str | None:
        if not self._function_stack and not self._class_stack:
            return None
        parts = [*self._class_stack, *self._function_stack]
        qual = ".".join(parts)
        return f"sym:{self.revision}:{self.module_id}:{qual}"

    def _is_type_checking_test(self, test: ast.AST) -> bool:
        name = _expr_name(test)
        return name in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}

    def visit_If(self, node: ast.If) -> None:
        type_checking = self._is_type_checking_test(node.test)
        self._conditional_depth += 1
        if type_checking:
            self._type_checking_depth += 1
        for child in node.body:
            self.visit(child)
        if type_checking:
            self._type_checking_depth -= 1
        for child in node.orelse:
            self.visit(child)
        self._conditional_depth -= 1

    def visit_Try(self, node: ast.Try) -> None:
        self._conditional_depth += 1
        for child in node.body:
            self.visit(child)
        for handler in node.handlers:
            self.visit(handler)
        for child in node.orelse:
            self.visit(child)
        for child in node.finalbody:
            self.visit(child)
        self._conditional_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._function_depth += 1
        self._function_stack.append(node.name)
        self.generic_visit(node)
        self._function_stack.pop()
        self._function_depth -= 1

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._function_depth += 1
        self._function_stack.append(node.name)
        self.generic_visit(node)
        self._function_stack.pop()
        self._function_depth -= 1

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                ImportDependency(
                    from_file=self.path,
                    imported_module=alias.name,
                    imported_names=[],
                    line=getattr(node, "lineno", None),
                    revision=self.revision,
                    source_module_id=self.module_id,
                    aliases=[],
                    module_alias=alias.asname,
                    relative_level=0,
                    column=getattr(node, "col_offset", None),
                    end_line=getattr(node, "end_lineno", None),
                    end_column=getattr(node, "end_col_offset", None),
                    declaration_kind=ImportDeclarationKind.ABSOLUTE_IMPORT,
                    is_conditional=self._conditional_depth > 0,
                    is_type_checking=self._type_checking_depth > 0,
                    enclosing_symbol_id=self._enclosing_symbol_id(),
                    in_function_scope=self._function_depth > 0,
                    statement_text=_statement_text(node, self.source),
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        level = node.level or 0
        if node.module:
            imported_module = node.module
        elif level > 0:
            imported_module = "." * level
        else:
            imported_module = "."

        if level > 0:
            kind = ImportDeclarationKind.RELATIVE_FROM_IMPORT
        else:
            kind = ImportDeclarationKind.FROM_IMPORT

        names: list[str] = []
        aliases: list[str] = []
        for alias in node.names:
            names.append(alias.name)
            aliases.append(alias.asname or "")

        self.imports.append(
            ImportDependency(
                from_file=self.path,
                imported_module=imported_module,
                imported_names=names,
                line=getattr(node, "lineno", None),
                revision=self.revision,
                source_module_id=self.module_id,
                aliases=aliases,
                module_alias=None,
                relative_level=level,
                column=getattr(node, "col_offset", None),
                end_line=getattr(node, "end_lineno", None),
                end_column=getattr(node, "end_col_offset", None),
                declaration_kind=kind,
                is_conditional=self._conditional_depth > 0,
                is_type_checking=self._type_checking_depth > 0,
                enclosing_symbol_id=self._enclosing_symbol_id(),
                in_function_scope=self._function_depth > 0,
                statement_text=_statement_text(node, self.source),
            )
        )

    def visit_Call(self, node: ast.Call) -> None:
        name = _expr_name(node.func)
        if name in {"__import__", "importlib.import_module"}:
            self.dynamic.append(
                DynamicImportObservation(
                    path=self.path,
                    line=getattr(node, "lineno", None),
                    column=getattr(node, "col_offset", None),
                    pattern=name,
                    explanation=(
                        "Dynamic import observed; not statically resolved in Phase 5.3.3"
                    ),
                    revision=self.revision,
                )
            )
        self.generic_visit(node)


def extract_imports(
    parsed: ParsedPythonFile,
    *,
    module_id: str,
) -> tuple[list[ImportDependency], list[DynamicImportObservation]]:
    visitor = _ImportVisitor(
        path=parsed.path,
        module_id=module_id,
        revision=parsed.revision,
        source=parsed.source,
    )
    visitor.visit(parsed.tree)
    imports = sorted(
        visitor.imports,
        key=lambda item: (
            item.line or 0,
            item.column or 0,
            item.imported_module,
            tuple(item.imported_names),
        ),
    )
    dynamic = sorted(
        visitor.dynamic,
        key=lambda item: (item.line or 0, item.column or 0, item.pattern),
    )
    return imports, dynamic
