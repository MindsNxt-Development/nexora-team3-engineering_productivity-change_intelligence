"""Conservative symbol reference and call extraction (Phase 5.3.5).

Uses local bindings and Phase 5.3.4 import resolutions. Does not infer runtime
types, execute code, or invent callees for unknown receivers.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from app.change_intelligence.analysis.python_parser import ParsedPythonFile
from app.change_intelligence.schemas.impact import (
    CallKind,
    CodeSymbol,
    ImpactConfidence,
    ImportClassification,
    ImportDeclarationKind,
    ImportDependency,
    ImportedSymbolResolutionStatus,
    SymbolKind,
    SymbolReference,
    SymbolReferenceKind,
    SymbolReferenceResolutionStatus,
)

_BUILTIN_NAMES = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "dict",
        "enumerate",
        "filter",
        "float",
        "getattr",
        "hasattr",
        "int",
        "isinstance",
        "len",
        "list",
        "map",
        "max",
        "min",
        "object",
        "print",
        "range",
        "repr",
        "set",
        "setattr",
        "sorted",
        "str",
        "sum",
        "super",
        "tuple",
        "type",
        "zip",
        "__import__",
    }
)


@dataclass
class _Binding:
    name: str
    kind: str  # "symbol" | "module" | "class" | "self" | "cls" | "ambiguous"
    symbol_id: str | None = None
    module_id: str | None = None
    file_path: str | None = None
    class_qualname: str | None = None
    explanation: str = ""


@dataclass
class _Scope:
    bindings: dict[str, _Binding] = field(default_factory=dict)


def _expr_text(node: ast.AST, source: str) -> str:
    segment = ast.get_source_segment(source, node)
    if segment is not None:
        return segment
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover
        return node.__class__.__name__


def _symbol_id(revision: str, module_id: str, qualname: str) -> str:
    return f"sym:{revision}:{module_id}:{qualname}"


def _build_import_bindings(
    imports: list[ImportDependency],
    *,
    file_path: str,
) -> dict[str, _Binding]:
    bindings: dict[str, _Binding] = {}
    for item in imports:
        if item.from_file != file_path:
            continue
        if item.classification not in {
            ImportClassification.INTERNAL_RESOLVED,
            ImportClassification.STDLIB,
            ImportClassification.EXTERNAL,
        }:
            # Still bind unresolved aliases locally as unresolved names? Skip —
            # references to them will be unresolved via missing binding / bare name.
            if item.classification == ImportClassification.AMBIGUOUS:
                local = item.module_alias or (
                    item.imported_module.split(".")[-1]
                    if item.declaration_kind == ImportDeclarationKind.ABSOLUTE_IMPORT
                    else None
                )
                if local:
                    bindings[local] = _Binding(
                        name=local,
                        kind="ambiguous",
                        explanation=item.resolution_explanation or "Ambiguous import",
                    )
            continue

        if item.declaration_kind == ImportDeclarationKind.ABSOLUTE_IMPORT:
            local = item.module_alias or item.imported_module.split(".")[-1]
            if item.classification == ImportClassification.INTERNAL_RESOLVED:
                bindings[local] = _Binding(
                    name=local,
                    kind="module",
                    module_id=item.resolved_module_id,
                    file_path=item.resolved_path,
                    explanation="Imported module alias/name",
                )
            else:
                bindings[local] = _Binding(
                    name=local,
                    kind="module",
                    module_id=item.absolute_module_name or item.imported_module,
                    explanation=f"Non-internal import ({item.classification})",
                )
            continue

        # from-import / relative-from
        for idx, imported_name in enumerate(item.imported_names):
            if imported_name == "*":
                continue
            alias = (
                item.aliases[idx]
                if idx < len(item.aliases) and item.aliases[idx]
                else imported_name
            )
            sym_res = None
            if idx < len(item.imported_symbol_resolutions):
                sym_res = item.imported_symbol_resolutions[idx]
            if (
                sym_res
                and sym_res.status == ImportedSymbolResolutionStatus.RESOLVED_SYMBOL
            ):
                bindings[alias] = _Binding(
                    name=alias,
                    kind="symbol",
                    symbol_id=sym_res.resolved_symbol_id,
                    module_id=sym_res.resolved_module_id or item.resolved_module_id,
                    file_path=sym_res.resolved_path or item.resolved_path,
                    explanation="Imported symbol",
                )
            elif (
                sym_res
                and sym_res.status == ImportedSymbolResolutionStatus.RESOLVED_SUBMODULE
            ):
                bindings[alias] = _Binding(
                    name=alias,
                    kind="module",
                    module_id=sym_res.resolved_module_id,
                    file_path=sym_res.resolved_path,
                    explanation="Imported submodule",
                )
            elif item.classification == ImportClassification.INTERNAL_RESOLVED:
                bindings[alias] = _Binding(
                    name=alias,
                    kind="symbol",
                    module_id=item.resolved_module_id,
                    file_path=item.resolved_path,
                    explanation=(
                        "Imported name from resolved module without symbol binding"
                    ),
                )
            else:
                bindings[alias] = _Binding(
                    name=alias,
                    kind="module",
                    module_id=item.absolute_module_name,
                    explanation=f"Imported from {item.classification}",
                )
    return bindings


def _index_symbols(
    symbols: list[CodeSymbol],
) -> tuple[dict[str, list[CodeSymbol]], dict[str, CodeSymbol]]:
    by_module_name: dict[str, list[CodeSymbol]] = {}
    by_id: dict[str, CodeSymbol] = {}
    for symbol in symbols:
        by_id[symbol.symbol_id] = symbol
        if symbol.module_id is None:
            continue
        by_module_name.setdefault(f"{symbol.module_id}:{symbol.name}", []).append(
            symbol
        )
    return by_module_name, by_id


class _ReferenceVisitor(ast.NodeVisitor):
    def __init__(
        self,
        *,
        parsed: ParsedPythonFile,
        module_id: str,
        imports: list[ImportDependency],
        symbols: list[CodeSymbol],
    ) -> None:
        self.path = parsed.path
        self.revision = parsed.revision
        self.source = parsed.source
        self.module_id = module_id
        self.references: list[SymbolReference] = []
        self._by_module_name, self._by_id = _index_symbols(symbols)
        self._module_symbols = [
            symbol for symbol in symbols if symbol.module_id == module_id
        ]
        self._scopes: list[_Scope] = [
            _Scope(bindings=_build_import_bindings(imports, file_path=parsed.path))
        ]
        self._class_stack: list[str] = []
        self._function_stack: list[str] = []
        self._skip_call_func_nodes: set[int] = set()
        # Seed module-level definitions once tree walk starts via visit Module body order.
        self._pending_module_defs = True

    def _enclosing_symbol_id(self) -> str | None:
        if not self._class_stack and not self._function_stack:
            return None
        qual = ".".join([*self._class_stack, *self._function_stack])
        return _symbol_id(self.revision, self.module_id, qual)

    def _enclosing_class_qualname(self) -> str | None:
        if not self._class_stack:
            return None
        return ".".join(self._class_stack)

    def _push_scope(self) -> None:
        self._scopes.append(_Scope())

    def _pop_scope(self) -> None:
        if len(self._scopes) > 1:
            self._scopes.pop()

    def _bind(self, binding: _Binding) -> None:
        self._scopes[-1].bindings[binding.name] = binding

    def _lookup(self, name: str) -> _Binding | None:
        for scope in reversed(self._scopes):
            if name in scope.bindings:
                return scope.bindings[name]
        return None

    def _local_symbol(self, qualname: str) -> CodeSymbol | None:
        sid = _symbol_id(self.revision, self.module_id, qualname)
        return self._by_id.get(sid)

    def _bind_definition(self, name: str, qualname: str, kind: SymbolKind) -> None:
        symbol = self._local_symbol(qualname)
        binding_kind = "class" if kind in {
            SymbolKind.CLASS,
            SymbolKind.NESTED_CLASS,
        } else "symbol"
        self._bind(
            _Binding(
                name=name,
                kind=binding_kind,
                symbol_id=symbol.symbol_id if symbol else None,
                module_id=self.module_id,
                file_path=self.path,
                class_qualname=qualname
                if binding_kind == "class"
                else self._enclosing_class_qualname(),
                explanation="Local definition",
            )
        )

    def _add_reference(self, reference: SymbolReference) -> None:
        self.references.append(reference)

    def _resolve_name_binding(self, name: str) -> _Binding | None:
        return self._lookup(name)

    def _method_symbol(self, class_qualname: str, method_name: str) -> CodeSymbol | None:
        qual = f"{class_qualname}.{method_name}"
        return self._local_symbol(qual)

    def _module_attr_symbol(
        self, module_id: str, attr: str
    ) -> tuple[CodeSymbol | None, str | None]:
        key = f"{module_id}:{attr}"
        matches = self._by_module_name.get(key, [])
        # Prefer top-level symbols (qualname == name).
        top = [item for item in matches if item.qualname == item.name]
        candidates = top or matches
        if len(candidates) == 1:
            return candidates[0], None
        if len(candidates) > 1:
            return None, f"Ambiguous attribute '{attr}' on module '{module_id}'"
        # Submodule not represented as CodeSymbol — leave unresolved attr on module.
        return None, None

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _visit_function(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> None:
        qual = ".".join([*self._class_stack, *self._function_stack, node.name])
        kind = SymbolKind.FUNCTION
        if self._class_stack and not self._function_stack:
            kind = SymbolKind.METHOD
        self._bind_definition(node.name, qual, kind)
        self._push_scope()
        # Bind parameters (including self/cls).
        for arg in list(node.args.posonlyargs) + list(node.args.args) + list(
            node.args.kwonlyargs
        ):
            if arg.arg == "self" and self._class_stack:
                self._bind(
                    _Binding(
                        name="self",
                        kind="self",
                        class_qualname=self._enclosing_class_qualname(),
                        module_id=self.module_id,
                        file_path=self.path,
                        explanation="Instance receiver",
                    )
                )
            elif arg.arg == "cls" and self._class_stack:
                self._bind(
                    _Binding(
                        name="cls",
                        kind="cls",
                        class_qualname=self._enclosing_class_qualname(),
                        module_id=self.module_id,
                        file_path=self.path,
                        explanation="Class receiver",
                    )
                )
            else:
                self._bind(
                    _Binding(
                        name=arg.arg,
                        kind="symbol",
                        explanation="Function parameter (type unknown)",
                    )
                )
        self._function_stack.append(node.name)
        for child in node.body:
            self.visit(child)
        self._function_stack.pop()
        self._pop_scope()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qual = ".".join([*self._class_stack, *self._function_stack, node.name])
        self._bind_definition(node.name, qual, SymbolKind.CLASS)
        self._push_scope()
        self._class_stack.append(node.name)
        for child in node.body:
            self.visit(child)
        self._class_stack.pop()
        self._pop_scope()

    def visit_Call(self, node: ast.Call) -> None:
        self._skip_call_func_nodes.add(id(node.func))
        reference = self._resolve_call(node)
        self._add_reference(reference)
        # Visit arguments / keywords / func children except re-emitting func Name.
        if isinstance(node.func, ast.Attribute):
            self.visit(node.func.value)
        for arg in node.args:
            self.visit(arg)
        for keyword in node.keywords:
            if keyword.value is not None:
                self.visit(keyword.value)

    def visit_Name(self, node: ast.Name) -> None:
        if not isinstance(node.ctx, ast.Load):
            return
        if id(node) in self._skip_call_func_nodes:
            return
        if node.id in _BUILTIN_NAMES:
            return
        binding = self._resolve_name_binding(node.id)
        expression = _expr_text(node, self.source)
        if binding is None:
            # Unbound / unknown — only record if it looks like a local module symbol name.
            matches = [
                symbol
                for symbol in self._module_symbols
                if symbol.name == node.id and symbol.qualname == node.id
            ]
            if len(matches) == 1:
                symbol = matches[0]
                self._add_reference(
                    SymbolReference(
                        file_path=self.path,
                        name=node.id,
                        kind=SymbolReferenceKind.NAME,
                        target_symbol_id=symbol.symbol_id,
                        line=getattr(node, "lineno", None),
                        revision=self.revision,
                        module_id=self.module_id,
                        start_col=getattr(node, "col_offset", None),
                        end_line=getattr(node, "end_lineno", None),
                        end_col=getattr(node, "end_col_offset", None),
                        enclosing_symbol_id=self._enclosing_symbol_id(),
                        expression=expression,
                        resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                        resolution_explanation="Resolved to module-level symbol",
                        call_kind=CallKind.NOT_A_CALL,
                        target_module_id=self.module_id,
                        target_file_path=self.path,
                        confidence=ImpactConfidence.HIGH,
                    )
                )
            return

        if binding.kind == "ambiguous":
            status = SymbolReferenceResolutionStatus.AMBIGUOUS
            confidence = ImpactConfidence.LOW
            target = None
        elif binding.symbol_id:
            status = SymbolReferenceResolutionStatus.RESOLVED
            confidence = ImpactConfidence.HIGH
            target = binding.symbol_id
        else:
            # Function parameters / self / cls and other local bindings without a
            # resolvable symbol or module target are scope bindings, not missing
            # repository dependencies. Do not emit NAME loads for them.
            if binding.kind in {"self", "cls"}:
                return
            if binding.kind == "symbol" and not binding.module_id:
                return
            status = SymbolReferenceResolutionStatus.UNRESOLVED
            confidence = ImpactConfidence.LOW
            target = None
        self._add_reference(
            SymbolReference(
                file_path=self.path,
                name=node.id,
                kind=SymbolReferenceKind.NAME,
                target_symbol_id=target,
                line=getattr(node, "lineno", None),
                revision=self.revision,
                module_id=self.module_id,
                start_col=getattr(node, "col_offset", None),
                end_line=getattr(node, "end_lineno", None),
                end_col=getattr(node, "end_col_offset", None),
                enclosing_symbol_id=self._enclosing_symbol_id(),
                expression=expression,
                resolution_status=status,
                resolution_explanation=binding.explanation or None,
                call_kind=CallKind.NOT_A_CALL,
                target_module_id=binding.module_id,
                target_file_path=binding.file_path,
                confidence=confidence,
            )
        )

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if not isinstance(node.ctx, ast.Load):
            return
        if id(node) in self._skip_call_func_nodes:
            # Still walk the value for nested refs.
            self.visit(node.value)
            return
        expression = _expr_text(node, self.source)
        reference = self._resolve_attribute_load(node, expression=expression)
        if reference is not None:
            self._add_reference(reference)
        self.visit(node.value)

    def _resolve_attribute_load(
        self, node: ast.Attribute, *, expression: str
    ) -> SymbolReference | None:
        # Only emit attribute refs for self/cls/module receivers we understand.
        if isinstance(node.value, ast.Name):
            binding = self._resolve_name_binding(node.value.id)
            if binding is None:
                return None
            if binding.kind in {"self", "cls"} and binding.class_qualname:
                method = self._method_symbol(binding.class_qualname, node.attr)
                if method is not None:
                    return SymbolReference(
                        file_path=self.path,
                        name=node.attr,
                        kind=SymbolReferenceKind.ATTRIBUTE,
                        target_symbol_id=method.symbol_id,
                        line=getattr(node, "lineno", None),
                        revision=self.revision,
                        module_id=self.module_id,
                        start_col=getattr(node, "col_offset", None),
                        end_line=getattr(node, "end_lineno", None),
                        end_col=getattr(node, "end_col_offset", None),
                        enclosing_symbol_id=self._enclosing_symbol_id(),
                        expression=expression,
                        resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                        resolution_explanation=(
                            f"Attribute on unambiguous {binding.kind} receiver"
                        ),
                        call_kind=CallKind.NOT_A_CALL,
                        target_module_id=self.module_id,
                        target_file_path=self.path,
                        confidence=ImpactConfidence.HIGH,
                    )
                return SymbolReference(
                    file_path=self.path,
                    name=node.attr,
                    kind=SymbolReferenceKind.ATTRIBUTE,
                    line=getattr(node, "lineno", None),
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=getattr(node, "col_offset", None),
                    end_line=getattr(node, "end_lineno", None),
                    end_col=getattr(node, "end_col_offset", None),
                    enclosing_symbol_id=self._enclosing_symbol_id(),
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
                    resolution_explanation=(
                        f"No unambiguous attribute '{node.attr}' on "
                        f"{binding.class_qualname}"
                    ),
                    call_kind=CallKind.NOT_A_CALL,
                    confidence=ImpactConfidence.LOW,
                )
            if binding.kind == "module" and binding.module_id:
                symbol, ambiguous = self._module_attr_symbol(
                    binding.module_id, node.attr
                )
                if ambiguous:
                    return SymbolReference(
                        file_path=self.path,
                        name=node.attr,
                        kind=SymbolReferenceKind.ATTRIBUTE,
                        line=getattr(node, "lineno", None),
                        revision=self.revision,
                        module_id=self.module_id,
                        start_col=getattr(node, "col_offset", None),
                        end_line=getattr(node, "end_lineno", None),
                        end_col=getattr(node, "end_col_offset", None),
                        enclosing_symbol_id=self._enclosing_symbol_id(),
                        expression=expression,
                        resolution_status=SymbolReferenceResolutionStatus.AMBIGUOUS,
                        resolution_explanation=ambiguous,
                        call_kind=CallKind.NOT_A_CALL,
                        target_module_id=binding.module_id,
                        target_file_path=binding.file_path,
                        confidence=ImpactConfidence.LOW,
                    )
                if symbol is not None:
                    return SymbolReference(
                        file_path=self.path,
                        name=node.attr,
                        kind=SymbolReferenceKind.ATTRIBUTE,
                        target_symbol_id=symbol.symbol_id,
                        line=getattr(node, "lineno", None),
                        revision=self.revision,
                        module_id=self.module_id,
                        start_col=getattr(node, "col_offset", None),
                        end_line=getattr(node, "end_lineno", None),
                        end_col=getattr(node, "end_col_offset", None),
                        enclosing_symbol_id=self._enclosing_symbol_id(),
                        expression=expression,
                        resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                        resolution_explanation="Attribute on imported module",
                        call_kind=CallKind.NOT_A_CALL,
                        target_module_id=symbol.module_id,
                        target_file_path=symbol.file_path,
                        confidence=ImpactConfidence.HIGH,
                    )
        return None

    def _resolve_call(self, node: ast.Call) -> SymbolReference:
        expression = _expr_text(node, self.source)
        line = getattr(node, "lineno", None)
        start_col = getattr(node, "col_offset", None)
        end_line = getattr(node, "end_lineno", None)
        end_col = getattr(node, "end_col_offset", None)
        enclosing = self._enclosing_symbol_id()

        # Dynamic call patterns (including getattr(...)() ).
        if isinstance(node.func, ast.Name) and node.func.id in {
            "getattr",
            "__import__",
        }:
            return SymbolReference(
                file_path=self.path,
                name=node.func.id,
                kind=SymbolReferenceKind.CALL,
                line=line,
                revision=self.revision,
                module_id=self.module_id,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                enclosing_symbol_id=enclosing,
                expression=expression,
                resolution_status=SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC,
                resolution_explanation="Dynamic call pattern is not statically resolved",
                call_kind=CallKind.UNKNOWN_CALL,
                confidence=ImpactConfidence.NONE,
            )
        if isinstance(node.func, ast.Call):
            inner = node.func
            inner_name = None
            if isinstance(inner.func, ast.Name):
                inner_name = inner.func.id
            elif isinstance(inner.func, ast.Attribute):
                inner_name = _expr_text(inner.func, self.source)
            if inner_name in {"getattr", "__import__"} or (
                inner_name is not None and inner_name.endswith("import_module")
            ):
                return SymbolReference(
                    file_path=self.path,
                    name=inner_name or expression,
                    kind=SymbolReferenceKind.CALL,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC,
                    resolution_explanation=(
                        "Call of a dynamic getattr/import expression is not statically resolved"
                    ),
                    call_kind=CallKind.UNKNOWN_CALL,
                    confidence=ImpactConfidence.NONE,
                )
        if isinstance(node.func, ast.Attribute):
            func_name = _expr_text(node.func, self.source)
            if func_name.endswith("import_module") or func_name == "importlib.import_module":
                return SymbolReference(
                    file_path=self.path,
                    name=func_name,
                    kind=SymbolReferenceKind.CALL,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC,
                    resolution_explanation="importlib.import_module is dynamic",
                    call_kind=CallKind.UNKNOWN_CALL,
                    confidence=ImpactConfidence.NONE,
                )

        # Name() call — function or constructor.
        if isinstance(node.func, ast.Name):
            name = node.func.id
            if name in _BUILTIN_NAMES:
                return SymbolReference(
                    file_path=self.path,
                    name=name,
                    kind=SymbolReferenceKind.CALL,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                    resolution_explanation="Built-in call",
                    call_kind=CallKind.FUNCTION_CALL,
                    confidence=ImpactConfidence.MEDIUM,
                )
            binding = self._resolve_name_binding(name)
            if binding is None:
                return SymbolReference(
                    file_path=self.path,
                    name=name,
                    kind=SymbolReferenceKind.CALL,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
                    resolution_explanation=f"No unambiguous binding for callee '{name}'",
                    call_kind=CallKind.UNKNOWN_CALL,
                    confidence=ImpactConfidence.NONE,
                )
            if binding.kind == "ambiguous":
                return SymbolReference(
                    file_path=self.path,
                    name=name,
                    kind=SymbolReferenceKind.CALL,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.AMBIGUOUS,
                    resolution_explanation=binding.explanation,
                    call_kind=CallKind.UNKNOWN_CALL,
                    confidence=ImpactConfidence.LOW,
                )
            if binding.kind == "cls" and binding.class_qualname:
                class_symbol = self._local_symbol(binding.class_qualname)
                return SymbolReference(
                    file_path=self.path,
                    name=name,
                    kind=SymbolReferenceKind.CALL,
                    target_symbol_id=(
                        class_symbol.symbol_id if class_symbol is not None else None
                    ),
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=(
                        SymbolReferenceResolutionStatus.RESOLVED
                        if class_symbol is not None
                        else SymbolReferenceResolutionStatus.UNRESOLVED
                    ),
                    resolution_explanation="Constructor-style call through cls",
                    call_kind=CallKind.CONSTRUCTOR_CALL,
                    target_module_id=self.module_id,
                    target_file_path=self.path,
                    confidence=ImpactConfidence.HIGH
                    if class_symbol is not None
                    else ImpactConfidence.LOW,
                )
            if binding.kind == "class" and binding.symbol_id:
                return SymbolReference(
                    file_path=self.path,
                    name=name,
                    kind=SymbolReferenceKind.CALL,
                    target_symbol_id=binding.symbol_id,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                    resolution_explanation="Constructor call to local/imported class",
                    call_kind=CallKind.CONSTRUCTOR_CALL,
                    target_module_id=binding.module_id,
                    target_file_path=binding.file_path,
                    confidence=ImpactConfidence.HIGH,
                )
            if binding.symbol_id:
                target = self._by_id.get(binding.symbol_id)
                call_kind = CallKind.FUNCTION_CALL
                if target and target.kind == SymbolKind.CLASS:
                    call_kind = CallKind.CONSTRUCTOR_CALL
                return SymbolReference(
                    file_path=self.path,
                    name=name,
                    kind=SymbolReferenceKind.CALL,
                    target_symbol_id=binding.symbol_id,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                    resolution_explanation="Call through unambiguous name binding",
                    call_kind=call_kind,
                    target_module_id=binding.module_id,
                    target_file_path=binding.file_path,
                    confidence=ImpactConfidence.HIGH,
                )
            return SymbolReference(
                file_path=self.path,
                name=name,
                kind=SymbolReferenceKind.CALL,
                line=line,
                revision=self.revision,
                module_id=self.module_id,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                enclosing_symbol_id=enclosing,
                expression=expression,
                resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
                resolution_explanation=(
                    binding.explanation or "Callee binding has no concrete symbol target"
                ),
                call_kind=CallKind.UNKNOWN_CALL,
                target_module_id=binding.module_id,
                target_file_path=binding.file_path,
                confidence=ImpactConfidence.LOW,
            )

        # Attribute call: self.m(), cls.m(), module.fn(), unknown.obj()
        if isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if isinstance(node.func.value, ast.Name):
                receiver = node.func.value.id
                binding = self._resolve_name_binding(receiver)
                if binding and binding.kind in {"self", "cls"} and binding.class_qualname:
                    method = self._method_symbol(binding.class_qualname, attr)
                    if method is not None:
                        return SymbolReference(
                            file_path=self.path,
                            name=f"{receiver}.{attr}",
                            kind=SymbolReferenceKind.CALL,
                            target_symbol_id=method.symbol_id,
                            line=line,
                            revision=self.revision,
                            module_id=self.module_id,
                            start_col=start_col,
                            end_line=end_line,
                            end_col=end_col,
                            enclosing_symbol_id=enclosing,
                            expression=expression,
                            resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                            resolution_explanation=(
                                f"Method call on unambiguous {binding.kind} receiver"
                            ),
                            call_kind=CallKind.METHOD_CALL,
                            target_module_id=self.module_id,
                            target_file_path=self.path,
                            confidence=ImpactConfidence.HIGH,
                        )
                    return SymbolReference(
                        file_path=self.path,
                        name=f"{receiver}.{attr}",
                        kind=SymbolReferenceKind.CALL,
                        line=line,
                        revision=self.revision,
                        module_id=self.module_id,
                        start_col=start_col,
                        end_line=end_line,
                        end_col=end_col,
                        enclosing_symbol_id=enclosing,
                        expression=expression,
                        resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
                        resolution_explanation=(
                            f"No unambiguous method '{attr}' on {binding.class_qualname}"
                        ),
                        call_kind=CallKind.METHOD_CALL,
                        confidence=ImpactConfidence.LOW,
                    )
                if binding and binding.kind == "module" and binding.module_id:
                    symbol, ambiguous = self._module_attr_symbol(binding.module_id, attr)
                    if ambiguous:
                        return SymbolReference(
                            file_path=self.path,
                            name=f"{receiver}.{attr}",
                            kind=SymbolReferenceKind.CALL,
                            line=line,
                            revision=self.revision,
                            module_id=self.module_id,
                            start_col=start_col,
                            end_line=end_line,
                            end_col=end_col,
                            enclosing_symbol_id=enclosing,
                            expression=expression,
                            resolution_status=SymbolReferenceResolutionStatus.AMBIGUOUS,
                            resolution_explanation=ambiguous,
                            call_kind=CallKind.FUNCTION_CALL,
                            target_module_id=binding.module_id,
                            target_file_path=binding.file_path,
                            confidence=ImpactConfidence.LOW,
                        )
                    if symbol is not None:
                        call_kind = (
                            CallKind.CONSTRUCTOR_CALL
                            if symbol.kind == SymbolKind.CLASS
                            else CallKind.FUNCTION_CALL
                        )
                        return SymbolReference(
                            file_path=self.path,
                            name=f"{receiver}.{attr}",
                            kind=SymbolReferenceKind.CALL,
                            target_symbol_id=symbol.symbol_id,
                            line=line,
                            revision=self.revision,
                            module_id=self.module_id,
                            start_col=start_col,
                            end_line=end_line,
                            end_col=end_col,
                            enclosing_symbol_id=enclosing,
                            expression=expression,
                            resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                            resolution_explanation="Call through imported module attribute",
                            call_kind=call_kind,
                            target_module_id=symbol.module_id,
                            target_file_path=symbol.file_path,
                            confidence=ImpactConfidence.HIGH,
                        )
                if binding and binding.kind == "class" and binding.class_qualname:
                    method = self._method_symbol(binding.class_qualname, attr)
                    if method is not None:
                        return SymbolReference(
                            file_path=self.path,
                            name=f"{receiver}.{attr}",
                            kind=SymbolReferenceKind.CALL,
                            target_symbol_id=method.symbol_id,
                            line=line,
                            revision=self.revision,
                            module_id=self.module_id,
                            start_col=start_col,
                            end_line=end_line,
                            end_col=end_col,
                            enclosing_symbol_id=enclosing,
                            expression=expression,
                            resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
                            resolution_explanation="Call through class object attribute",
                            call_kind=CallKind.METHOD_CALL,
                            target_module_id=binding.module_id,
                            target_file_path=binding.file_path,
                            confidence=ImpactConfidence.MEDIUM,
                        )
                # Unknown receiver type — deliberately unresolved.
                return SymbolReference(
                    file_path=self.path,
                    name=f"{receiver}.{attr}",
                    kind=SymbolReferenceKind.CALL,
                    line=line,
                    revision=self.revision,
                    module_id=self.module_id,
                    start_col=start_col,
                    end_line=end_line,
                    end_col=end_col,
                    enclosing_symbol_id=enclosing,
                    expression=expression,
                    resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
                    resolution_explanation=(
                        f"Method/attribute call on '{receiver}' with unknown static type; "
                        "not confirmed"
                    ),
                    call_kind=CallKind.METHOD_CALL,
                    confidence=ImpactConfidence.NONE,
                )

            return SymbolReference(
                file_path=self.path,
                name=attr,
                kind=SymbolReferenceKind.CALL,
                line=line,
                revision=self.revision,
                module_id=self.module_id,
                start_col=start_col,
                end_line=end_line,
                end_col=end_col,
                enclosing_symbol_id=enclosing,
                expression=expression,
                resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
                resolution_explanation=(
                    "Call receiver expression is not a simple name; not confirmed"
                ),
                call_kind=CallKind.UNKNOWN_CALL,
                confidence=ImpactConfidence.NONE,
            )

        return SymbolReference(
            file_path=self.path,
            name=_expr_text(node.func, self.source),
            kind=SymbolReferenceKind.CALL,
            line=line,
            revision=self.revision,
            module_id=self.module_id,
            start_col=start_col,
            end_line=end_line,
            end_col=end_col,
            enclosing_symbol_id=enclosing,
            expression=expression,
            resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
            resolution_explanation="Unsupported callee expression shape",
            call_kind=CallKind.UNKNOWN_CALL,
            confidence=ImpactConfidence.NONE,
        )


def extract_references(
    parsed: ParsedPythonFile,
    *,
    module_id: str,
    imports: list[ImportDependency],
    symbols: list[CodeSymbol],
) -> list[SymbolReference]:
    visitor = _ReferenceVisitor(
        parsed=parsed,
        module_id=module_id,
        imports=imports,
        symbols=symbols,
    )
    visitor.visit(parsed.tree)
    return sorted(
        visitor.references,
        key=lambda item: (
            item.line or 0,
            item.start_col or 0,
            item.kind.value,
            item.name,
            item.expression or "",
        ),
    )
