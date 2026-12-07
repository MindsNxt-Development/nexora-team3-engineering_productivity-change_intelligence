"""Phase 5.6.3 — static test↔production relationship analysis.

Consumes Phase 5.6.2 discovery output and the Phase 5.3 dependency extraction
result (module index, resolved imports, symbols, references). Does not
re-resolve imports or re-extract symbols. Never imports or executes
repository code.

The only test-specific extension is receiver resolution for method calls on
imported production classes, which the Phase 5.3 reference extractor leaves
unresolved (it binds from-imported classes as plain symbols and does not track
local assignments).
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha1
from pathlib import PurePosixPath

from app.change_intelligence.analysis.python_parser import ParsedPythonFile
from app.change_intelligence.analysis.test_discovery import (
    is_conventional_test_file_path,
)
from app.change_intelligence.schemas.dependency_extraction import (
    DependencyExtractionResult,
    ExtractionFileErrorCategory,
    ExtractionStatus,
)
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
from app.change_intelligence.schemas.test_recommendation import (
    TestCase,
    TestCaseKind,
    TestCodeRelationship,
    TestCodeRelationshipType,
    TestDiscoveryProvenance,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestFile,
    TestFileDiscoveryStatus,
    TestRecommendationConfidence,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
    TestRelationshipCoverage,
    TestRelationshipObservation,
    TestRelationshipObservationKind,
    TestRelationshipResolutionStatus,
    TestRelationshipScope,
    TestRelationshipStrength,
    TestRelationshipTargetKind,
)

_CLASS_KINDS = frozenset({SymbolKind.CLASS, SymbolKind.NESTED_CLASS})
_METHOD_KINDS = frozenset(
    {SymbolKind.METHOD, SymbolKind.STATIC_METHOD, SymbolKind.CLASS_METHOD}
)
_FUNCTION_KINDS = frozenset(
    {SymbolKind.FUNCTION, SymbolKind.ASYNC_FUNCTION, SymbolKind.NESTED_FUNCTION}
)
_TEST_SUPPORT_DIRS = frozenset({"tests", "test"})
_NON_PRODUCTION_IMPORTS = frozenset(
    {ImportClassification.STDLIB, ImportClassification.EXTERNAL}
)

_CONFIDENCE_RANK = {
    TestRecommendationConfidence.NONE: 0,
    TestRecommendationConfidence.LOW: 1,
    TestRecommendationConfidence.MEDIUM: 2,
    TestRecommendationConfidence.HIGH: 3,
}
_STRENGTH_RANK = {
    TestRelationshipStrength.AMBIGUOUS: 0,
    TestRelationshipStrength.WEAK: 1,
    TestRelationshipStrength.STRONG: 2,
}
_IMPACT_TO_CONFIDENCE = {
    ImpactConfidence.HIGH: TestRecommendationConfidence.HIGH,
    ImpactConfidence.MEDIUM: TestRecommendationConfidence.MEDIUM,
    ImpactConfidence.LOW: TestRecommendationConfidence.LOW,
    ImpactConfidence.NONE: TestRecommendationConfidence.NONE,
}
_SCOPE_ORDER = {
    TestRelationshipScope.TEST_CASE: 0,
    TestRelationshipScope.TEST_CLASS: 1,
    TestRelationshipScope.FILE: 2,
}

LIMIT_MODULE_IMPORT = (
    "Module import establishes a module-level relationship only; it does not "
    "prove that any production symbol is tested"
)
LIMIT_SYMBOL_IMPORT = (
    "Imported symbol is not proof that it is called or behaviourally tested"
)
LIMIT_REFERENCE = (
    "Symbol reference without a call does not prove the symbol is exercised"
)
LIMIT_CALL = (
    "Static call/instantiation evidence does not prove behavioural coverage "
    "or that the test executes this path"
)
LIMIT_INFERRED_RECEIVER = (
    "Receiver type inferred from a single local constructor assignment; "
    "runtime type is not verified"
)

_RESULT_LIMITATIONS = [
    "Relationships are static AST evidence only; they do not prove behavioural "
    "coverage, test execution, or measured code coverage",
    LIMIT_MODULE_IMPORT,
    "Only resolved internal production targets produce relationships; "
    "unresolved, ambiguous, external, stdlib and dynamic evidence is reported "
    "as observations",
    "Test-support targets (conventional test files, conftest.py, and files "
    "under tests/ or test/ directories) are not treated as production code",
    "References to stdlib/external names, untyped parameters and self/cls "
    "receivers are counted but not reported individually",
    "Inherited methods and attribute chains deeper than one receiver are not "
    "resolved",
]


def is_test_support_path(path: str) -> bool:
    """Paths that are test infrastructure rather than production code."""
    norm = PurePosixPath(path.replace("\\", "/"))
    if norm.name == "conftest.py" or is_conventional_test_file_path(str(norm)):
        return True
    return any(part in _TEST_SUPPORT_DIRS for part in norm.parts[:-1])


def _digest(*parts: object) -> str:
    return sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class _Owner:
    scope: TestRelationshipScope
    test_case: TestCase | None

    @property
    def case_id(self) -> str | None:
        return self.test_case.test_case_id if self.test_case else None


@dataclass
class _ImportName:
    item: ImportDependency
    symbol_status: ImportedSymbolResolutionStatus | None = None
    symbol_id: str | None = None


@dataclass
class _FunctionScope:
    stores: Counter[str] = field(default_factory=Counter)
    ctor_assignments: dict[str, tuple[int, int, int]] = field(default_factory=dict)


@dataclass
class _RelAcc:
    owner: _Owner
    test_file: TestFile
    relationship_type: TestCodeRelationshipType
    target_kind: TestRelationshipTargetKind
    target_symbol: CodeSymbol | None
    target_module_id: str | None
    target_file_path: str | None
    target_name: str | None
    strength: TestRelationshipStrength
    confidence: TestRecommendationConfidence
    limitations: list[str]
    explanation: str
    evidence: dict[str, TestEvidenceReference] = field(default_factory=dict)


def _target_kind(symbol: CodeSymbol) -> TestRelationshipTargetKind:
    if symbol.kind in _CLASS_KINDS:
        return TestRelationshipTargetKind.CLASS
    if symbol.kind in _METHOD_KINDS:
        return TestRelationshipTargetKind.METHOD
    if symbol.kind in _FUNCTION_KINDS:
        return TestRelationshipTargetKind.FUNCTION
    return TestRelationshipTargetKind.UNKNOWN


def _min_confidence(
    a: TestRecommendationConfidence, b: TestRecommendationConfidence
) -> TestRecommendationConfidence:
    return a if _CONFIDENCE_RANK[a] <= _CONFIDENCE_RANK[b] else b


def _import_names(imports: list[ImportDependency]) -> dict[str, _ImportName]:
    """Local name → import, using the same binding names as Phase 5.3.5."""
    names: dict[str, _ImportName] = {}
    for item in imports:
        if item.declaration_kind == ImportDeclarationKind.ABSOLUTE_IMPORT:
            local = item.module_alias or item.imported_module.split(".")[-1]
            names[local] = _ImportName(item=item)
            continue
        for idx, imported in enumerate(item.imported_names):
            if imported == "*":
                continue
            alias = (
                item.aliases[idx]
                if idx < len(item.aliases) and item.aliases[idx]
                else imported
            )
            res = (
                item.imported_symbol_resolutions[idx]
                if idx < len(item.imported_symbol_resolutions)
                else None
            )
            names[alias] = _ImportName(
                item=item,
                symbol_status=res.status if res else None,
                symbol_id=res.resolved_symbol_id if res else None,
            )
    return names


class _ScopeCollector(ast.NodeVisitor):
    """Collect per-function local stores using Phase 5.3 qualname conventions."""

    def __init__(self) -> None:
        self.functions: dict[str, _FunctionScope] = {}
        self.module_stores: set[str] = set()
        self._stack: list[str] = []
        self._in_function = 0

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if not self._stack:
            self.module_stores.add(node.name)
        self._stack.append(node.name)
        for child in node.body:
            self.visit(child)
        self._stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if not self._stack:
            self.module_stores.add(node.name)
        self._stack.append(node.name)
        qual = ".".join(self._stack)
        scope = _FunctionScope()
        args = node.args
        for arg in [
            *args.posonlyargs,
            *args.args,
            *args.kwonlyargs,
            *([args.vararg] if args.vararg else []),
            *([args.kwarg] if args.kwarg else []),
        ]:
            scope.stores[arg.arg] += 1
        for sub in ast.walk(node):
            if sub is node:
                continue
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                scope.stores[sub.id] += 1
            elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                for alias in sub.names:
                    scope.stores[(alias.asname or alias.name).split(".")[0]] += 1
            elif isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                scope.stores[sub.name] += 1
            elif isinstance(sub, ast.ExceptHandler) and sub.name:
                scope.stores[sub.name] += 1
        for stmt in node.body:
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
                and isinstance(stmt.value, ast.Call)
            ):
                scope.ctor_assignments[stmt.targets[0].id] = (
                    stmt.value.lineno,
                    stmt.value.col_offset,
                    stmt.lineno,
                )
        self.functions[qual] = scope
        self._in_function += 1
        for child in node.body:
            self.visit(child)
        self._in_function -= 1
        self._stack.pop()

    def visit_Assign(self, node: ast.Assign) -> None:
        if not self._stack:
            for target in node.targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name):
                        self.module_stores.add(sub.id)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if not self._stack and isinstance(node.target, ast.Name):
            self.module_stores.add(node.target.id)


class _FileAnalyzer:
    def __init__(
        self,
        *,
        revision: str,
        test_file: TestFile,
        module_id: str,
        cases: list[TestCase],
        imports: list[ImportDependency],
        references: list[SymbolReference],
        dynamic_sites: set[tuple[int | None, int | None]],
        symbols_by_id: dict[str, CodeSymbol],
        symbols_by_module_qual: dict[tuple[str, str], list[CodeSymbol]],
        parsed: ParsedPythonFile | None,
        sink: _Sink,
    ) -> None:
        self.revision = revision
        self.test_file = test_file
        self.path = test_file.path
        self.module_id = module_id
        self.cases_by_qual = {(c.qualname or c.name): c for c in cases}
        self.imports = imports
        self.references = references
        self.dynamic_sites = dynamic_sites
        self.symbols_by_id = symbols_by_id
        self.symbols_by_module_qual = symbols_by_module_qual
        self.import_names = _import_names(imports)
        self.sink = sink
        self._prefix = f"sym:{revision}:{module_id}:"
        self.scopes: _ScopeCollector | None = None
        if parsed is not None:
            collector = _ScopeCollector()
            collector.visit(parsed.tree)
            self.scopes = collector
        self.call_sites: set[tuple[int | None, int | None]] = {
            (ref.line, ref.start_col)
            for ref in references
            if ref.kind == SymbolReferenceKind.CALL
        }
        self.ctor_refs: dict[tuple[int, int], SymbolReference] = {
            (ref.line, ref.start_col): ref
            for ref in references
            if ref.kind == SymbolReferenceKind.CALL
            and ref.call_kind == CallKind.CONSTRUCTOR_CALL
            and ref.resolution_status == SymbolReferenceResolutionStatus.RESOLVED
            and ref.line is not None
            and ref.start_col is not None
        }

    # -- attribution ------------------------------------------------------

    def _qual(self, enclosing_symbol_id: str | None) -> str | None:
        if enclosing_symbol_id and enclosing_symbol_id.startswith(self._prefix):
            return enclosing_symbol_id[len(self._prefix):]
        return None

    def _owner(self, enclosing_symbol_id: str | None) -> _Owner:
        qual = self._qual(enclosing_symbol_id)
        if qual is None:
            return _Owner(TestRelationshipScope.FILE, None)
        parts = qual.split(".")
        for n in range(len(parts), 0, -1):
            case = self.cases_by_qual.get(".".join(parts[:n]))
            if case is None:
                continue
            if case.kind == TestCaseKind.CLASS:
                return _Owner(TestRelationshipScope.TEST_CLASS, case)
            return _Owner(TestRelationshipScope.TEST_CASE, case)
        return _Owner(TestRelationshipScope.FILE, None)

    # -- evidence ---------------------------------------------------------

    def _evidence(
        self,
        *,
        tag: str,
        line: int | None,
        column: int | None,
        end_line: int | None,
        summary: str,
        explanation: str | None,
    ) -> TestEvidenceReference:
        ref = f"{self.path}:{line}" if line else self.path
        if line and column is not None:
            ref = f"{ref}:{column}"
        return TestEvidenceReference(
            evidence_id=f"ev:{_digest(self.path, self.revision, tag, line, column, summary)}",
            source_kind=TestDiscoveryProvenance.AST_PARSE,
            reference=ref,
            summary=summary,
            file_path=self.path,
            start_line=line,
            end_line=end_line or line,
            revision=self.revision,
            explanation=explanation,
        )

    def _import_evidence(self, item: ImportDependency) -> TestEvidenceReference:
        return self._evidence(
            tag="import",
            line=item.line,
            column=item.column,
            end_line=item.end_line,
            summary=item.statement_text or f"import {item.imported_module}",
            explanation=item.resolution_explanation,
        )

    def _ref_evidence(self, ref: SymbolReference, tag: str) -> TestEvidenceReference:
        return self._evidence(
            tag=f"ref:{tag}:{ref.kind.value}",
            line=ref.line,
            column=ref.start_col,
            end_line=ref.end_line,
            summary=ref.expression or ref.name,
            explanation=ref.resolution_explanation,
        )

    # -- imports ----------------------------------------------------------

    def analyze_imports(self) -> None:
        for item in self.imports:
            owner = self._owner(item.enclosing_symbol_id)
            classification = item.classification
            if classification == ImportClassification.STDLIB:
                self._observe_import(
                    item, owner, TestRelationshipObservationKind.STDLIB_IMPORT,
                    TestRelationshipResolutionStatus.UNSUPPORTED,
                    "Standard-library import is not a production-code target",
                )
                continue
            if classification == ImportClassification.EXTERNAL:
                self._observe_import(
                    item, owner, TestRelationshipObservationKind.EXTERNAL_IMPORT,
                    TestRelationshipResolutionStatus.UNSUPPORTED,
                    "External-package import is not a production-code target",
                )
                continue
            if classification == ImportClassification.AMBIGUOUS:
                self._observe_import(
                    item, owner, TestRelationshipObservationKind.AMBIGUOUS_IMPORT,
                    TestRelationshipResolutionStatus.AMBIGUOUS,
                    item.resolution_explanation or "Ambiguous import",
                )
                continue
            if classification != ImportClassification.INTERNAL_RESOLVED:
                self._observe_import(
                    item, owner, TestRelationshipObservationKind.UNRESOLVED_IMPORT,
                    TestRelationshipResolutionStatus.UNRESOLVED,
                    item.resolution_explanation or "Import could not be resolved",
                )
                continue

            self._module_import(
                item, owner, item.resolved_module_id, item.resolved_path
            )
            if item.declaration_kind == ImportDeclarationKind.ABSOLUTE_IMPORT:
                continue
            for res in item.imported_symbol_resolutions:
                if res.status == ImportedSymbolResolutionStatus.RESOLVED_SUBMODULE:
                    self._module_import(
                        item, owner, res.resolved_module_id, res.resolved_path
                    )
                elif res.status == ImportedSymbolResolutionStatus.RESOLVED_SYMBOL:
                    self._symbol_import(item, owner, res.resolved_symbol_id, res.name)
                else:
                    self.sink.observe(
                        self._observation(
                            owner=owner,
                            kind=TestRelationshipObservationKind.UNRESOLVED_IMPORTED_NAME,
                            status=TestRelationshipResolutionStatus.UNRESOLVED,
                            name=res.name,
                            module_name=item.absolute_module_name or item.imported_module,
                            line=item.line,
                            column=item.column,
                            expression=item.statement_text,
                            evidence=self._import_evidence(item),
                            explanation=res.explanation
                            or f"Imported name '{res.name}' was not resolved",
                        )
                    )

    def _module_import(
        self,
        item: ImportDependency,
        owner: _Owner,
        module_id: str | None,
        module_path: str | None,
    ) -> None:
        if not module_id or not module_path:
            return
        if is_test_support_path(module_path):
            self.sink.test_support_skipped += 1
            return
        self.sink.relate(
            _RelAcc(
                owner=owner,
                test_file=self.test_file,
                relationship_type=TestCodeRelationshipType.IMPORTS_MODULE,
                target_kind=TestRelationshipTargetKind.MODULE,
                target_symbol=None,
                target_module_id=module_id,
                target_file_path=module_path,
                target_name=module_id,
                strength=TestRelationshipStrength.STRONG,
                confidence=TestRecommendationConfidence.MEDIUM,
                limitations=[LIMIT_MODULE_IMPORT],
                explanation=f"Test file imports production module '{module_id}'",
            ),
            self._import_evidence(item),
        )

    def _symbol_import(
        self,
        item: ImportDependency,
        owner: _Owner,
        symbol_id: str | None,
        name: str,
    ) -> None:
        symbol = self.symbols_by_id.get(symbol_id or "")
        if symbol is None:
            return
        if is_test_support_path(symbol.file_path):
            self.sink.test_support_skipped += 1
            return
        self.sink.relate(
            _RelAcc(
                owner=owner,
                test_file=self.test_file,
                relationship_type=TestCodeRelationshipType.IMPORTS_SYMBOL,
                target_kind=_target_kind(symbol),
                target_symbol=symbol,
                target_module_id=symbol.module_id,
                target_file_path=symbol.file_path,
                target_name=symbol.qualname or symbol.name,
                strength=TestRelationshipStrength.STRONG,
                confidence=TestRecommendationConfidence.MEDIUM,
                limitations=[LIMIT_SYMBOL_IMPORT],
                explanation=(
                    f"Test file selectively imports '{name}' from "
                    f"'{symbol.module_id}'"
                ),
            ),
            self._import_evidence(item),
        )

    def _observe_import(
        self,
        item: ImportDependency,
        owner: _Owner,
        kind: TestRelationshipObservationKind,
        status: TestRelationshipResolutionStatus,
        explanation: str,
    ) -> None:
        self.sink.observe(
            self._observation(
                owner=owner,
                kind=kind,
                status=status,
                name=None,
                module_name=item.absolute_module_name or item.imported_module,
                line=item.line,
                column=item.column,
                expression=item.statement_text,
                evidence=self._import_evidence(item),
                explanation=explanation,
            )
        )

    # -- references -------------------------------------------------------

    def analyze_references(self) -> None:
        for ref in self.references:
            owner = self._owner(ref.enclosing_symbol_id)
            status = ref.resolution_status
            if status == SymbolReferenceResolutionStatus.RESOLVED:
                self._resolved_reference(ref, owner)
            elif status == SymbolReferenceResolutionStatus.AMBIGUOUS:
                self._observe_ref(
                    ref, owner, TestRelationshipObservationKind.AMBIGUOUS_REFERENCE,
                    TestRelationshipResolutionStatus.AMBIGUOUS,
                )
            elif status == SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC:
                if (ref.line, ref.start_col) in self.dynamic_sites:
                    continue
                self._observe_ref(
                    ref, owner, TestRelationshipObservationKind.DYNAMIC_REFERENCE,
                    TestRelationshipResolutionStatus.UNSUPPORTED,
                )
            else:
                self._unresolved_reference(ref, owner)

    def _resolved_reference(self, ref: SymbolReference, owner: _Owner) -> None:
        symbol = self.symbols_by_id.get(ref.target_symbol_id or "")
        if symbol is None:
            self.sink.non_production_skipped += 1
            return
        if is_test_support_path(symbol.file_path):
            self.sink.test_support_skipped += 1
            return
        if (
            ref.kind != SymbolReferenceKind.CALL
            and (ref.line, ref.start_col) in self.call_sites
        ):
            # Receiver name of a call at the same site; the call carries the evidence.
            self.sink.non_production_skipped += 1
            return
        kind = _target_kind(symbol)
        if ref.kind == SymbolReferenceKind.CALL:
            rel_type = {
                TestRelationshipTargetKind.CLASS: TestCodeRelationshipType.INSTANTIATES_CLASS,
                TestRelationshipTargetKind.METHOD: TestCodeRelationshipType.CALLS_METHOD,
            }.get(kind, TestCodeRelationshipType.CALLS_FUNCTION)
            confidence = TestRecommendationConfidence.HIGH
            limitation = LIMIT_CALL
        else:
            rel_type = TestCodeRelationshipType.REFERENCES_SYMBOL
            confidence = TestRecommendationConfidence.MEDIUM
            limitation = LIMIT_REFERENCE
        if ref.confidence is not None:
            confidence = _min_confidence(confidence, _IMPACT_TO_CONFIDENCE[ref.confidence])
        self.sink.relate(
            _RelAcc(
                owner=owner,
                test_file=self.test_file,
                relationship_type=rel_type,
                target_kind=kind,
                target_symbol=symbol,
                target_module_id=symbol.module_id,
                target_file_path=symbol.file_path,
                target_name=symbol.qualname or symbol.name,
                strength=TestRelationshipStrength.STRONG,
                confidence=confidence,
                limitations=[limitation],
                explanation=(
                    f"{rel_type.value.replace('_', ' ').capitalize()} "
                    f"'{symbol.qualname or symbol.name}' in '{symbol.module_id}' "
                    f"({ref.resolution_explanation or 'resolved by Phase 5.3.5'})"
                ),
            ),
            self._ref_evidence(ref, "resolved"),
        )

    def _unresolved_reference(self, ref: SymbolReference, owner: _Owner) -> None:
        if self._try_receiver_resolution(ref, owner):
            return
        explanation = ref.resolution_explanation or ""
        if ref.kind != SymbolReferenceKind.CALL:
            head = ref.name.split(".")[0]
            entry = self.import_names.get(head)
            if (
                entry is None
                or entry.item.classification in _NON_PRODUCTION_IMPORTS
                or entry.symbol_status is None
                or entry.symbol_status == ImportedSymbolResolutionStatus.RESOLVED_SUBMODULE
            ):
                # Untyped locals/parameters, module-name loads (already captured
                # as import relationships) and non-production names.
                self.sink.non_production_skipped += 1
                return
            self._observe_ref(
                ref, owner, TestRelationshipObservationKind.UNRESOLVED_REFERENCE,
                TestRelationshipResolutionStatus.UNRESOLVED,
            )
            return

        if "not a simple name" in explanation or "Unsupported callee" in explanation:
            self._observe_ref(
                ref, owner, TestRelationshipObservationKind.UNSUPPORTED_RECEIVER,
                TestRelationshipResolutionStatus.UNSUPPORTED,
            )
            return
        head = ref.name.split(".")[0]
        if head in {"self", "cls"}:
            self.sink.non_production_skipped += 1
            return
        entry = self.import_names.get(head)
        if entry is not None:
            if entry.item.classification in _NON_PRODUCTION_IMPORTS:
                self.sink.non_production_skipped += 1
                return
            self._observe_ref(
                ref, owner, TestRelationshipObservationKind.UNRESOLVED_REFERENCE,
                TestRelationshipResolutionStatus.UNRESOLVED,
            )
            return
        if ref.call_kind == CallKind.METHOD_CALL:
            self._observe_ref(
                ref, owner, TestRelationshipObservationKind.UNSUPPORTED_RECEIVER,
                TestRelationshipResolutionStatus.UNSUPPORTED,
            )
            return
        self._observe_ref(
            ref, owner, TestRelationshipObservationKind.UNRESOLVED_REFERENCE,
            TestRelationshipResolutionStatus.UNRESOLVED,
        )

    def _locally_bound(self, qual: str | None, name: str) -> bool:
        if self.scopes is None:
            return True
        if name in self.scopes.module_stores:
            return True
        if qual is None:
            return False
        parts = qual.split(".")
        for n in range(len(parts), 0, -1):
            scope = self.scopes.functions.get(".".join(parts[:n]))
            if scope is not None and scope.stores.get(name):
                return True
        return False

    def _method_of(self, cls: CodeSymbol, attr: str) -> CodeSymbol | None:
        if cls.module_id is None:
            return None
        matches = [
            s
            for s in self.symbols_by_module_qual.get(
                (cls.module_id, f"{cls.qualname or cls.name}.{attr}"), []
            )
            if s.kind in _METHOD_KINDS
        ]
        return matches[0] if len(matches) == 1 else None

    def _try_receiver_resolution(self, ref: SymbolReference, owner: _Owner) -> bool:
        if (
            ref.kind != SymbolReferenceKind.CALL
            or ref.call_kind != CallKind.METHOD_CALL
            or self.scopes is None
        ):
            return False
        parts = ref.name.split(".")
        if len(parts) != 2 or parts[0] in {"self", "cls"}:
            return False
        receiver, attr = parts
        qual = self._qual(ref.enclosing_symbol_id)

        # A. Method accessed on a statically imported production class.
        entry = self.import_names.get(receiver)
        if (
            entry is not None
            and entry.symbol_status == ImportedSymbolResolutionStatus.RESOLVED_SYMBOL
            and not self._locally_bound(qual, receiver)
        ):
            cls = self.symbols_by_id.get(entry.symbol_id or "")
            if cls is not None and cls.kind in _CLASS_KINDS:
                method = self._method_of(cls, attr)
                if method is not None and not is_test_support_path(method.file_path):
                    self._relate_method(
                        ref, owner, method,
                        strength=TestRelationshipStrength.STRONG,
                        confidence=TestRecommendationConfidence.HIGH,
                        limitations=[LIMIT_CALL],
                        how=f"accessed on imported class '{cls.qualname}'",
                    )
                    return True
            return False

        # B. Method on a local bound once to a resolved production constructor.
        if qual is None:
            return False
        scope = self.scopes.functions.get(qual)
        if scope is None or scope.stores.get(receiver) != 1:
            return False
        assignment = scope.ctor_assignments.get(receiver)
        if assignment is None:
            return False
        call_line, call_col, stmt_line = assignment
        if ref.line is None or ref.line <= stmt_line:
            return False
        ctor = self.ctor_refs.get((call_line, call_col))
        if ctor is None:
            return False
        cls = self.symbols_by_id.get(ctor.target_symbol_id or "")
        if cls is None or cls.kind not in _CLASS_KINDS:
            return False
        method = self._method_of(cls, attr)
        if method is None or is_test_support_path(method.file_path):
            return False
        self._relate_method(
            ref, owner, method,
            strength=TestRelationshipStrength.WEAK,
            confidence=TestRecommendationConfidence.MEDIUM,
            limitations=[LIMIT_CALL, LIMIT_INFERRED_RECEIVER],
            how=(
                f"on local '{receiver}' assigned from '{cls.qualname}(...)' "
                f"at line {stmt_line}"
            ),
        )
        return True

    def _relate_method(
        self,
        ref: SymbolReference,
        owner: _Owner,
        method: CodeSymbol,
        *,
        strength: TestRelationshipStrength,
        confidence: TestRecommendationConfidence,
        limitations: list[str],
        how: str,
    ) -> None:
        self.sink.relate(
            _RelAcc(
                owner=owner,
                test_file=self.test_file,
                relationship_type=TestCodeRelationshipType.CALLS_METHOD,
                target_kind=TestRelationshipTargetKind.METHOD,
                target_symbol=method,
                target_module_id=method.module_id,
                target_file_path=method.file_path,
                target_name=method.qualname or method.name,
                strength=strength,
                confidence=confidence,
                limitations=limitations,
                explanation=f"Calls method '{method.qualname}' {how}",
            ),
            self._ref_evidence(ref, "receiver"),
        )

    def _observe_ref(
        self,
        ref: SymbolReference,
        owner: _Owner,
        kind: TestRelationshipObservationKind,
        status: TestRelationshipResolutionStatus,
    ) -> None:
        self.sink.observe(
            self._observation(
                owner=owner,
                kind=kind,
                status=status,
                name=ref.name,
                module_name=ref.target_module_id,
                line=ref.line,
                column=ref.start_col,
                expression=ref.expression,
                evidence=self._ref_evidence(ref, kind.value),
                explanation=ref.resolution_explanation or kind.value,
            )
        )

    def analyze_dynamic_imports(self, sites: list[tuple[int | None, int | None, str]]) -> None:
        for line, column, pattern in sites:
            owner = self._owner(self._enclosing_for_line(line))
            self.sink.observe(
                self._observation(
                    owner=owner,
                    kind=TestRelationshipObservationKind.DYNAMIC_IMPORT,
                    status=TestRelationshipResolutionStatus.UNSUPPORTED,
                    name=pattern,
                    module_name=None,
                    line=line,
                    column=column,
                    expression=pattern,
                    evidence=self._evidence(
                        tag="dynamic_import",
                        line=line,
                        column=column,
                        end_line=line,
                        summary=pattern,
                        explanation="Dynamic import is not statically resolved",
                    ),
                    explanation="Dynamic import is not statically resolved",
                )
            )

    def _enclosing_for_line(self, line: int | None) -> str | None:
        for ref in self.references:
            if ref.line == line and ref.enclosing_symbol_id:
                return ref.enclosing_symbol_id
        return None

    def _observation(
        self,
        *,
        owner: _Owner,
        kind: TestRelationshipObservationKind,
        status: TestRelationshipResolutionStatus,
        name: str | None,
        module_name: str | None,
        line: int | None,
        column: int | None,
        expression: str | None,
        evidence: TestEvidenceReference,
        explanation: str,
    ) -> TestRelationshipObservation:
        return TestRelationshipObservation(
            observation_id=(
                "testobs:"
                + _digest(
                    self.test_file.repository_id, self.revision, self.path,
                    owner.scope.value, owner.case_id, kind.value, line, column, name,
                    module_name,
                )
            ),
            kind=kind,
            scope=owner.scope,
            test_file_id=self.test_file.test_file_id,
            test_file_path=self.path,
            test_case_id=owner.case_id,
            resolution_status=status,
            confidence=TestRecommendationConfidence.NONE,
            name=name,
            module_name=module_name,
            line=line,
            column=column,
            expression=expression,
            evidence=[evidence],
            limitations=["Observation only — not a production-code relationship"],
            explanation=explanation,
        )


@dataclass
class _Sink:
    repository_id: str
    revision: str
    relationships: dict[tuple, _RelAcc] = field(default_factory=dict)
    observations: dict[str, TestRelationshipObservation] = field(default_factory=dict)
    test_support_skipped: int = 0
    non_production_skipped: int = 0

    def relate(self, acc: _RelAcc, evidence: TestEvidenceReference) -> None:
        target = (
            acc.target_symbol.symbol_id
            if acc.target_symbol is not None
            else f"module:{acc.target_module_id}"
        )
        key = (
            acc.test_file.path,
            acc.owner.scope.value,
            acc.owner.case_id or "",
            acc.relationship_type.value,
            target,
        )
        existing = self.relationships.get(key)
        if existing is None:
            acc.evidence[evidence.evidence_id] = evidence
            self.relationships[key] = acc
            return
        existing.evidence.setdefault(evidence.evidence_id, evidence)
        if _CONFIDENCE_RANK[acc.confidence] > _CONFIDENCE_RANK[existing.confidence]:
            existing.confidence = acc.confidence
            existing.explanation = acc.explanation
        if _STRENGTH_RANK[acc.strength] > _STRENGTH_RANK[existing.strength]:
            existing.strength = acc.strength
        for lim in acc.limitations:
            if lim not in existing.limitations:
                existing.limitations.append(lim)

    def observe(self, obs: TestRelationshipObservation) -> None:
        self.observations.setdefault(obs.observation_id, obs)

    def build_relationships(self) -> list[TestCodeRelationship]:
        out: list[TestCodeRelationship] = []
        for key, acc in self.relationships.items():
            evidence = sorted(
                acc.evidence.values(),
                key=lambda e: (e.start_line or 0, e.reference, e.evidence_id),
            )
            out.append(
                TestCodeRelationship(
                    relationship_id="testrel:" + _digest(self.repository_id, self.revision, *key),
                    test_case_id=acc.owner.case_id,
                    test_file_id=acc.test_file.test_file_id,
                    test_file_path=acc.test_file.path,
                    scope=acc.owner.scope,
                    target_kind=acc.target_kind,
                    target_file_path=acc.target_file_path,
                    target_module_id=acc.target_module_id,
                    target_symbol_id=(
                        acc.target_symbol.symbol_id if acc.target_symbol else None
                    ),
                    target_symbol_name=acc.target_name,
                    relationship_type=acc.relationship_type,
                    strength=acc.strength,
                    resolution_status=TestRelationshipResolutionStatus.RESOLVED,
                    confidence=acc.confidence,
                    evidence=evidence,
                    limitations=list(acc.limitations),
                    explanation=acc.explanation,
                )
            )
        return sorted(
            out,
            key=lambda r: (
                r.test_file_path or "",
                _SCOPE_ORDER[r.scope],
                r.test_case_id or "",
                r.relationship_type.value,
                r.target_symbol_id or r.target_module_id or "",
            ),
        )

    def build_observations(self) -> list[TestRelationshipObservation]:
        return sorted(
            self.observations.values(),
            key=lambda o: (
                o.test_file_path,
                o.line or 0,
                o.column or 0,
                o.kind.value,
                o.observation_id,
            ),
        )


def _failed(
    *,
    repository_id: str,
    revision: str,
    analyzed_at: datetime,
    discovery: TestDiscoveryResult | None,
    extraction_id: str | None,
    explanation: str,
    limitations: list[str],
) -> TestRelationshipAnalysisResult:
    return TestRelationshipAnalysisResult(
        analysis_id="testrelanalysis:" + _digest(repository_id, revision, "failed"),
        repository_id=repository_id,
        revision=revision,
        status=TestRelationshipAnalysisStatus.FAILED,
        analyzed_at=analyzed_at,
        discovery_id=discovery.discovery_id if discovery else None,
        discovery_status=discovery.status if discovery else None,
        extraction_id=extraction_id,
        coverage=TestRelationshipCoverage(
            explanation="Relationship analysis failed before test files were analyzed"
        ),
        limitations=limitations,
        explanation=explanation,
    )


def build_test_code_relationships(
    *,
    discovery: TestDiscoveryResult,
    extraction: DependencyExtractionResult | None,
    parsed_test_files: Mapping[str, ParsedPythonFile] | None = None,
    analyzed_at: datetime | None = None,
) -> TestRelationshipAnalysisResult:
    """Pure builder: discovery + Phase 5.3 extraction → relationship result."""
    analyzed_at = analyzed_at or datetime.now(tz=UTC)
    repository_id = discovery.repository_id
    revision = discovery.revision
    parsed_test_files = parsed_test_files or {}

    if discovery.status in {
        TestDiscoveryStatus.FAILED,
        TestDiscoveryStatus.NOT_IMPLEMENTED,
    }:
        return _failed(
            repository_id=repository_id,
            revision=revision,
            analyzed_at=analyzed_at,
            discovery=discovery,
            extraction_id=extraction.extraction_id if extraction else None,
            explanation="Test discovery did not produce a reliable result",
            limitations=[
                *discovery.limitations,
                "Relationship analysis requires a successful discovery result",
            ],
        )
    if discovery.status == TestDiscoveryStatus.EMPTY:
        return TestRelationshipAnalysisResult(
            analysis_id="testrelanalysis:"
            + _digest(repository_id, revision, discovery.discovery_id, "empty"),
            repository_id=repository_id,
            revision=revision,
            status=TestRelationshipAnalysisStatus.EMPTY,
            analyzed_at=analyzed_at,
            discovery_id=discovery.discovery_id,
            discovery_status=discovery.status,
            extraction_id=extraction.extraction_id if extraction else None,
            provenance=[TestDiscoveryProvenance.PATH_INVENTORY],
            limitations=[
                "No discovered tests; empty relationship analysis is not a failure"
            ],
            explanation="Discovery found no tests; no relationships to analyze",
        )
    if extraction is None or extraction.status in {
        ExtractionStatus.FAILED,
        ExtractionStatus.REPOSITORY_NOT_FOUND,
        ExtractionStatus.REVISION_NOT_FOUND,
    }:
        return _failed(
            repository_id=repository_id,
            revision=revision,
            analyzed_at=analyzed_at,
            discovery=discovery,
            extraction_id=extraction.extraction_id if extraction else None,
            explanation="Phase 5.3 dependency extraction unavailable",
            limitations=[
                "Relationship analysis requires the Phase 5.3 module index, "
                "resolved imports, symbols and references",
                *(extraction.coverage.limitations[:3] if extraction else []),
            ],
        )

    symbols_by_id = {s.symbol_id: s for s in extraction.symbols}
    symbols_by_module_qual: dict[tuple[str, str], list[CodeSymbol]] = {}
    for s in extraction.symbols:
        if s.module_id is not None:
            symbols_by_module_qual.setdefault(
                (s.module_id, s.qualname or s.name), []
            ).append(s)
    module_by_path = {m.path: m for m in extraction.modules}
    analyzed_paths = set(extraction.analyzed_files)

    sink = _Sink(repository_id=repository_id, revision=revision)
    limitations = list(_RESULT_LIMITATIONS)
    analyzable = [
        tf
        for tf in discovery.test_files
        if tf.discovery_status
        in {
            TestFileDiscoveryStatus.DISCOVERED,
            TestFileDiscoveryStatus.PARTIALLY_DISCOVERED,
        }
    ]
    files_analyzed = 0
    files_without_extraction: list[str] = []
    files_without_ast: list[str] = []

    for test_file in sorted(analyzable, key=lambda t: t.path):
        module = module_by_path.get(test_file.path)
        if module is None or test_file.path not in analyzed_paths:
            files_without_extraction.append(test_file.path)
            continue
        parsed = parsed_test_files.get(test_file.path)
        if parsed is None:
            files_without_ast.append(test_file.path)
        cases = [c for c in discovery.test_cases if c.file_path == test_file.path]
        imports = [i for i in extraction.imports if i.from_file == test_file.path]
        refs = [r for r in extraction.symbol_references if r.file_path == test_file.path]
        dynamic = [
            (d.line, d.column, d.pattern)
            for d in extraction.dynamic_import_observations
            if d.path == test_file.path
        ]
        analyzer = _FileAnalyzer(
            revision=revision,
            test_file=test_file,
            module_id=module.module_id,
            cases=cases,
            imports=imports,
            references=refs,
            dynamic_sites={(line, col) for line, col, _ in dynamic},
            symbols_by_id=symbols_by_id,
            symbols_by_module_qual=symbols_by_module_qual,
            parsed=parsed,
            sink=sink,
        )
        analyzer.analyze_imports()
        analyzer.analyze_references()
        analyzer.analyze_dynamic_imports(dynamic)
        files_analyzed += 1

    relationships = sink.build_relationships()
    observations = sink.build_observations()

    production_errors = sorted(
        {
            err.path
            for err in extraction.file_errors
            if err.path.endswith(".py")
            and err.category != ExtractionFileErrorCategory.SKIPPED_NON_PYTHON
            and not is_test_support_path(err.path)
        }
    )
    if production_errors:
        limitations.append(
            "Production module analysis is incomplete for: "
            + ", ".join(production_errors)
            + "; relationships to these modules may be missing or unresolved"
        )
    if files_without_extraction:
        limitations.append(
            "Phase 5.3 extraction did not cover discovered test file(s): "
            + ", ".join(files_without_extraction)
        )
    if files_without_ast:
        limitations.append(
            "Receiver resolution skipped (AST unavailable) for: "
            + ", ".join(files_without_ast)
        )
    if discovery.status == TestDiscoveryStatus.PARTIAL:
        limitations.append(
            "Test discovery was partial; relationships cover discovered tests only"
        )

    partial = bool(
        discovery.status == TestDiscoveryStatus.PARTIAL
        or production_errors
        or files_without_extraction
        or files_without_ast
    )
    status = (
        TestRelationshipAnalysisStatus.PARTIAL
        if partial
        else TestRelationshipAnalysisStatus.COMPLETE
    )

    runnable_cases = [
        c
        for c in discovery.test_cases
        if c.kind != TestCaseKind.CLASS
        and c.file_path in {t.path for t in analyzable}
        and c.file_path not in files_without_extraction
    ]
    related_cases = {
        r.test_case_id
        for r in relationships
        if r.scope == TestRelationshipScope.TEST_CASE and r.test_case_id
    }
    obs_counter = Counter(o.kind for o in observations)
    coverage = TestRelationshipCoverage(
        test_files_considered=len(analyzable),
        test_files_analyzed=files_analyzed,
        test_files_without_extraction=len(files_without_extraction),
        test_cases_considered=len(runnable_cases),
        test_cases_with_relationships=len(related_cases),
        test_cases_without_relationships=len(runnable_cases) - len(related_cases),
        test_level_relationships=sum(
            1 for r in relationships if r.scope == TestRelationshipScope.TEST_CASE
        ),
        class_level_relationships=sum(
            1 for r in relationships if r.scope == TestRelationshipScope.TEST_CLASS
        ),
        file_level_relationships=sum(
            1 for r in relationships if r.scope == TestRelationshipScope.FILE
        ),
        unresolved_observations=sum(
            obs_counter[k]
            for k in (
                TestRelationshipObservationKind.UNRESOLVED_IMPORT,
                TestRelationshipObservationKind.UNRESOLVED_IMPORTED_NAME,
                TestRelationshipObservationKind.UNRESOLVED_REFERENCE,
                TestRelationshipObservationKind.UNSUPPORTED_RECEIVER,
            )
        ),
        ambiguous_observations=sum(
            obs_counter[k]
            for k in (
                TestRelationshipObservationKind.AMBIGUOUS_IMPORT,
                TestRelationshipObservationKind.AMBIGUOUS_REFERENCE,
            )
        ),
        external_or_stdlib_observations=sum(
            obs_counter[k]
            for k in (
                TestRelationshipObservationKind.STDLIB_IMPORT,
                TestRelationshipObservationKind.EXTERNAL_IMPORT,
            )
        ),
        dynamic_observations=sum(
            obs_counter[k]
            for k in (
                TestRelationshipObservationKind.DYNAMIC_IMPORT,
                TestRelationshipObservationKind.DYNAMIC_REFERENCE,
            )
        ),
        test_support_references_skipped=sink.test_support_skipped,
        non_production_references_skipped=sink.non_production_skipped,
        production_modules_indexed=sum(
            1 for m in extraction.modules if not is_test_support_path(m.path)
        ),
        limitations=[
            "Counts describe static relationship evidence — not executed or "
            "measured code coverage"
        ],
    )

    fingerprint = "|".join(
        [*(r.relationship_id for r in relationships), *(o.observation_id for o in observations)]
    )
    return TestRelationshipAnalysisResult(
        analysis_id="testrelanalysis:"
        + _digest(
            repository_id, revision, discovery.discovery_id,
            extraction.extraction_id, fingerprint,
        ),
        repository_id=repository_id,
        revision=revision,
        status=status,
        analyzed_at=analyzed_at,
        discovery_id=discovery.discovery_id,
        discovery_status=discovery.status,
        extraction_id=extraction.extraction_id,
        relationships=relationships,
        observations=observations,
        coverage=coverage,
        provenance=[
            TestDiscoveryProvenance.PATH_INVENTORY,
            TestDiscoveryProvenance.REPOSITORY_SNAPSHOT,
            TestDiscoveryProvenance.AST_PARSE,
        ],
        limitations=list(dict.fromkeys(limitations)),
        explanation=(
            f"Analyzed {files_analyzed} test file(s): {len(relationships)} resolved "
            f"production relationship(s) and {len(observations)} observation(s); "
            f"{len(related_cases)} of {len(runnable_cases)} test case(s) have "
            "test-level relationships"
        ),
    )
