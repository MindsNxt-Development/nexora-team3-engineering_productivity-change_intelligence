"""Phase 5.2 additive contracts for future repository impact analysis.

Data shapes only. No extraction, graph construction, or impact traversal here.
No persistence. Task identity is optional — impact analysis is repository-scoped.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext


class SymbolKind(StrEnum):
    FUNCTION = "function"
    ASYNC_FUNCTION = "async_function"
    CLASS = "class"
    METHOD = "method"
    STATIC_METHOD = "static_method"
    CLASS_METHOD = "class_method"
    NESTED_FUNCTION = "nested_function"
    NESTED_CLASS = "nested_class"
    MODULE = "module"
    VARIABLE = "variable"
    UNKNOWN = "unknown"


class ImportDeclarationKind(StrEnum):
    """Syntactic import form — resolution is a separate phase."""

    ABSOLUTE_IMPORT = "absolute_import"
    FROM_IMPORT = "from_import"
    RELATIVE_FROM_IMPORT = "relative_from_import"


class SymbolReferenceKind(StrEnum):
    """How a symbol appears in source — distinct from confirmed call edges."""

    NAME = "name"
    ATTRIBUTE = "attribute"
    CALL = "call"


class SymbolReferenceResolutionStatus(StrEnum):
    """Phase 5.3.5 static reference/call resolution outcome."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"
    UNSUPPORTED_DYNAMIC = "unsupported_dynamic"


class CallKind(StrEnum):
    """Narrower call classification when ``SymbolReferenceKind.CALL`` applies."""

    FUNCTION_CALL = "function_call"
    METHOD_CALL = "method_call"
    CONSTRUCTOR_CALL = "constructor_call"
    UNKNOWN_CALL = "unknown_call"
    NOT_A_CALL = "not_a_call"


class ImportResolutionStatus(StrEnum):
    """Legacy path-resolution flag — prefer ``ImportClassification`` for detail."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"


class ImportClassification(StrEnum):
    """Phase 5.3.4 module-level import classification."""

    INTERNAL_RESOLVED = "internal_resolved"
    STDLIB = "stdlib"
    EXTERNAL = "external"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"


class ImportedSymbolResolutionStatus(StrEnum):
    """Resolution of a name imported from a module (distinct from module resolution)."""

    RESOLVED_SYMBOL = "resolved_symbol"
    RESOLVED_SUBMODULE = "resolved_submodule"
    UNRESOLVED = "unresolved"
    NOT_APPLICABLE = "not_applicable"


class ImportedSymbolResolution(CanonicalContext):
    name: str = Field(min_length=1)
    alias: str | None = None
    status: ImportedSymbolResolutionStatus
    resolved_symbol_id: str | None = None
    resolved_module_id: str | None = None
    resolved_path: str | None = None
    explanation: str | None = None


class DependencyEdgeKind(StrEnum):
    IMPORT = "import"
    CALL = "call"
    INHERIT = "inherit"
    POSSIBLE = "possible"


class ImpactRelationshipKind(StrEnum):
    """Keep relationship concepts distinct; do not conflate name refs with calls."""

    CONFIRMED_IMPORT = "confirmed_import"
    CONFIRMED_CALL = "confirmed_call"
    SYMBOL_REFERENCE = "symbol_reference"
    POSSIBLE_DEPENDENCY = "possible_dependency"
    UNRESOLVED_DEPENDENCY = "unresolved_dependency"
    UNSUPPORTED_ANALYSIS = "unsupported_analysis"
    INCOMPLETE_COVERAGE = "incomplete_coverage"
    # Phase 5.4 additive — the component itself changed between base and head.
    CHANGED_COMPONENT = "changed_component"


class ImpactEffectKind(StrEnum):
    """Direct vs transitive (indirect) impact — not a severity or risk score."""

    DIRECT = "direct"
    INDIRECT = "indirect"


class ImpactConfidence(StrEnum):
    """Qualitative confidence only — no numeric scores or risk ratings.

    - high: confirmed import or resolved call with loaded source evidence
    - medium: resolved symbol reference, or import with partial path resolution
    - low: possible/ambiguous dependency only
    - none: unsupported analysis or missing evidence (no impact claim)
    """

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class ChangedSymbolBasis(StrEnum):
    DIFF_HUNK = "diff_hunk"
    FILE_ADDED = "file_added"
    FILE_REMOVED = "file_removed"
    UNCERTAIN = "uncertain"
    # Phase 5.4 additive bases for structural symbol comparison.
    SYMBOL_ADDED = "symbol_added"
    SYMBOL_REMOVED = "symbol_removed"
    SYMBOL_MODIFIED = "symbol_modified"


class ImpactAnalysisStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"
    NOT_IMPLEMENTED = "not_implemented"


class ImpactEvidenceReference(CanonicalContext):
    """Traceable evidence for a future impact finding or dependency edge."""

    source_file_path: str | None = None
    target_file_path: str | None = None
    symbol_name: str | None = None
    relationship_kind: ImpactRelationshipKind | None = None
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    method: str = Field(
        min_length=1,
        description="Analysis method identifier, e.g. python_ast (future)",
    )
    revision: str | None = None
    explanation: str | None = None


class CodeSymbol(CanonicalContext):
    symbol_id: str = Field(min_length=1)
    file_path: str = Field(min_length=1)
    name: str = Field(min_length=1)
    qualname: str | None = None
    kind: SymbolKind
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    revision: str | None = None
    # Phase 5.3.1+ additive optional fields (backward compatible).
    module_id: str | None = None
    parent_symbol_id: str | None = None
    start_col: int | None = Field(default=None, ge=0)
    end_col: int | None = Field(default=None, ge=0)
    decorators: list[str] = Field(default_factory=list)
    base_expressions: list[str] = Field(default_factory=list)


class ImportDependency(CanonicalContext):
    """Syntactic import relationship — not a confirmed call."""

    from_file: str = Field(min_length=1)
    imported_module: str = Field(min_length=1)
    imported_names: list[str] = Field(default_factory=list)
    line: int | None = Field(default=None, ge=1)
    resolution: ImportResolutionStatus = ImportResolutionStatus.UNRESOLVED
    resolved_path: str | None = None
    revision: str | None = None
    # Phase 5.3.1+ additive optional fields (backward compatible).
    source_module_id: str | None = None
    aliases: list[str] = Field(default_factory=list)
    module_alias: str | None = None
    relative_level: int = Field(default=0, ge=0)
    column: int | None = Field(default=None, ge=0)
    end_line: int | None = Field(default=None, ge=1)
    end_column: int | None = Field(default=None, ge=0)
    declaration_kind: ImportDeclarationKind | None = None
    is_conditional: bool = False
    is_type_checking: bool = False
    enclosing_symbol_id: str | None = None
    in_function_scope: bool = False
    statement_text: str | None = None
    # Phase 5.3.4 additive resolution fields (backward compatible).
    classification: ImportClassification | None = None
    resolved_module_id: str | None = None
    resolution_method: str | None = None
    resolution_explanation: str | None = None
    absolute_module_name: str | None = None
    imported_symbol_resolutions: list[ImportedSymbolResolution] = Field(
        default_factory=list
    )


class SymbolReference(CanonicalContext):
    """Name/attribute/call site reference.

    ``kind=call`` alone does not imply a confirmed callee. Use
    ``resolution_status`` and ``call_kind`` for Phase 5.3.5 outcomes.
    """

    file_path: str = Field(min_length=1)
    name: str = Field(min_length=1)
    kind: SymbolReferenceKind
    target_symbol_id: str | None = None
    line: int | None = Field(default=None, ge=1)
    revision: str | None = None
    # Phase 5.3.1+ additive optional fields (backward compatible).
    module_id: str | None = None
    start_col: int | None = Field(default=None, ge=0)
    end_line: int | None = Field(default=None, ge=1)
    end_col: int | None = Field(default=None, ge=0)
    enclosing_symbol_id: str | None = None
    # Phase 5.3.5 additive resolution fields.
    expression: str | None = None
    resolution_status: SymbolReferenceResolutionStatus | None = None
    resolution_explanation: str | None = None
    call_kind: CallKind | None = None
    target_module_id: str | None = None
    target_file_path: str | None = None
    confidence: ImpactConfidence | None = None


class DependencyEdge(CanonicalContext):
    from_file: str = Field(min_length=1)
    to_file: str = Field(min_length=1)
    edge_kind: DependencyEdgeKind
    evidence: list[ImpactEvidenceReference] = Field(default_factory=list)


class ChangedSymbol(CanonicalContext):
    file_path: str = Field(min_length=1)
    symbol_id: str | None = None
    symbol_name: str | None = None
    change_basis: ChangedSymbolBasis
    evidence: list[ImpactEvidenceReference] = Field(default_factory=list)


class DependencyPathHop(CanonicalContext):
    """One hop on a reverse-dependency impact path (Phase 5.4)."""

    from_node_id: str = Field(min_length=1)
    to_node_id: str | None = None
    edge_id: str | None = None
    edge_type: str | None = None
    from_file_path: str | None = None
    to_file_path: str | None = None
    explanation: str | None = None


class ImpactFinding(CanonicalContext):
    finding_id: str = Field(min_length=1)
    impacted_path: str = Field(min_length=1)
    impacted_symbol: CodeSymbol | None = None
    relationship_kind: ImpactRelationshipKind
    confidence: ImpactConfidence
    explanation: str = Field(min_length=1)
    evidence: list[ImpactEvidenceReference] = Field(default_factory=list)
    changed_path: str | None = None
    depth: int | None = Field(default=None, ge=0)
    # Phase 5.4 additive fields (optional for backward compatibility).
    impact_effect: ImpactEffectKind | None = None
    dependency_path: list[DependencyPathHop] = Field(default_factory=list)
    resolution_status: str | None = None
    limitations: list[str] = Field(default_factory=list)


class ImpactCoverageGapKind(StrEnum):
    """Why impact coverage is incomplete. Each kind is set only from observed evidence."""

    MISSING_FILES = "missing_files"
    TRUNCATED_FILES = "truncated_files"
    UNSUPPORTED_FILES = "unsupported_files"
    BINARY_FILES = "binary_files"
    FILES_NOT_PARSED = "files_not_parsed"
    UNAVAILABLE_COMPARISONS = "unavailable_comparisons"
    UNRESOLVED_INTERNAL_IMPORTS = "unresolved_internal_imports"
    TRAVERSAL_INCOMPLETE = "traversal_incomplete"
    EXTRACTION_PARTIAL = "extraction_partial"


class ImpactCoverageGap(CanonicalContext):
    kind: ImpactCoverageGapKind
    items: list[str] = Field(default_factory=list)
    source_paths: list[str] = Field(
        default_factory=list,
        description="Files where the gap was observed, e.g. the importer of an unresolved module",
    )


class ImpactCoverage(CanonicalContext):
    languages_supported: list[str] = Field(default_factory=list)
    languages_analyzed: list[str] = Field(default_factory=list)
    files_requested: list[str] = Field(default_factory=list)
    files_loaded: list[str] = Field(default_factory=list)
    missing_files: list[str] = Field(default_factory=list)
    truncated_files: list[str] = Field(default_factory=list)
    unsupported_paths: list[str] = Field(default_factory=list)
    binary_paths: list[str] = Field(default_factory=list)
    incomplete_coverage: bool = False
    limitations: list[str] = Field(default_factory=list)
    gaps: list[ImpactCoverageGap] = Field(default_factory=list)


class RepositoryImpactAnalysisResult(CanonicalContext):
    """Envelope for repository impact analysis.

    Task identity is optional. Analysis must not invent PR→task relationships.
    Phase 5.4 fills findings via structural graph traversal; schema_version stays
    ``5.0`` for the core envelope. Unified Phase 5.4 payloads live in
    ``repository_impact.UnifiedImpactAnalysisResult``.
    """

    analysis_id: str = Field(min_length=1)
    schema_version: Literal["5.0"] = "5.0"
    status: ImpactAnalysisStatus
    analyzed_at: datetime
    repository_id: str = Field(min_length=1)
    pull_request_id: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    base_revision: str | None = None
    head_revision: str | None = None
    task_id: str | None = None
    phase4_analysis_id: str | None = None
    findings: list[ImpactFinding] = Field(default_factory=list)
    coverage: ImpactCoverage
    explanation: str = Field(min_length=1)
