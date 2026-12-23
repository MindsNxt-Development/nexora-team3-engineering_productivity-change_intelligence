"""Phase 5.4 repository impact analysis contracts.

Additive to Phase 5.1–5.3. No risk scores, merge decisions, or LLM output.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from pydantic import Field

if TYPE_CHECKING:
    from app.change_intelligence.schemas.scope_evidence import ScopeEvidenceSpine
    from app.change_intelligence.schemas.semantic_scope import SemanticScopeAnalysis

from app.change_intelligence.schemas.analysis import (
    ChangeClassification,
    CodeChangeAnalysisResult,
    FileChangeAnalysis,
    MappingAssociationSummary,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.dependency_extraction import (
    DependencyExtractionResult,
)
from app.change_intelligence.schemas.dependency_graph import DependencyGraph
from app.change_intelligence.schemas.impact import (
    ChangedSymbol,
    ImpactAnalysisStatus,
    ImpactCoverage,
    ImpactEvidenceReference,
    ImpactFinding,
    RepositoryImpactAnalysisResult,
)


class FileRevisionChangeKind(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    UNCHANGED = "unchanged"
    COMPARISON_UNAVAILABLE = "comparison_unavailable"


class SymbolRevisionChangeKind(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"


class TraversalCompleteness(StrEnum):
    COMPLETE = "complete"
    DEPTH_LIMITED = "depth_limited"
    NODE_LIMITED = "node_limited"
    INCOMPLETE_GRAPH = "incomplete_graph"
    NOT_RUN = "not_run"


class ScopeComparisonAvailability(StrEnum):
    AVAILABLE = "available"
    SKIPPED_NO_PR = "skipped_no_pr"
    SKIPPED_NO_USABLE_MAPPING = "skipped_no_usable_mapping"
    SKIPPED_INCOMPLETE_TASK = "skipped_incomplete_task"
    SKIPPED_NOT_REQUESTED = "skipped_not_requested"


class FileRevisionChange(CanonicalContext):
    path: str = Field(min_length=1)
    change_kind: FileRevisionChangeKind
    base_availability: str | None = None
    head_availability: str | None = None
    language_hint: str | None = None
    evidence: list[ImpactEvidenceReference] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    # Phase 5.4.1 additive — content-identical add/delete peer when detectable.
    possible_rename_peer: str | None = None


class SymbolRevisionChange(CanonicalContext):
    """Structural symbol delta between base and head (revision-agnostic identity)."""

    stable_key: str = Field(min_length=1)
    change_kind: SymbolRevisionChangeKind
    file_path: str = Field(min_length=1)
    module_id: str | None = None
    qualname: str | None = None
    name: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    base_symbol_id: str | None = None
    head_symbol_id: str | None = None
    changed_symbol: ChangedSymbol | None = None
    evidence: list[ImpactEvidenceReference] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class BaseHeadChangeSummary(CanonicalContext):
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    file_changes: list[FileRevisionChange] = Field(default_factory=list)
    symbol_changes: list[SymbolRevisionChange] = Field(default_factory=list)
    added_files: list[str] = Field(default_factory=list)
    modified_files: list[str] = Field(default_factory=list)
    deleted_files: list[str] = Field(default_factory=list)
    unavailable_files: list[str] = Field(default_factory=list)
    added_symbol_count: int = Field(ge=0, default=0)
    modified_symbol_count: int = Field(ge=0, default=0)
    deleted_symbol_count: int = Field(ge=0, default=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class TraversalLimits(CanonicalContext):
    max_depth: int = Field(ge=0, default=8)
    max_nodes: int = Field(ge=1, default=500)


class TraversalReport(CanonicalContext):
    completeness: TraversalCompleteness
    max_depth_configured: int = Field(ge=0)
    max_nodes_configured: int = Field(ge=1)
    nodes_visited: int = Field(ge=0, default=0)
    max_depth_reached: int = Field(ge=0, default=0)
    truncated: bool = False
    unresolved_edge_encounters: int = Field(ge=0, default=0)
    limitations: list[str] = Field(default_factory=list)


class TaskScopeComparisonResult(CanonicalContext):
    """Task/PR scope findings — independent of repository impact findings."""

    availability: ScopeComparisonAvailability
    overall_classification: OverallScopeClassification | None = None
    file_classifications: list[FileChangeAnalysis] = Field(default_factory=list)
    mapping: MappingAssociationSummary | None = None
    unresolved_mappings: list[MappingAssociationSummary] = Field(default_factory=list)
    phase4_analysis: CodeChangeAnalysisResult | None = None
    # Phase 8.1 additive — Module 4/5/7 evidence for future semantic scope work.
    # Does not alter availability, classifications, or decision consumers.
    evidence_spine: ScopeEvidenceSpine | None = None
    # Phase 8.2/8.3 additive — deterministic semantic fulfilment assessments.
    # Independent of Module 5/6 lexical classifications; risk scoring unchanged.
    # Phase 8.3 may surface evidence-backed conditions/warnings in readiness only.
    semantic_scope: SemanticScopeAnalysis | None = None
    explanation: str = Field(min_length=1)
    limitations: list[str] = Field(default_factory=list)


class UnresolvedDependencyNote(CanonicalContext):
    label: str = Field(min_length=1)
    source_file_path: str | None = None
    edge_id: str | None = None
    resolution_status: str | None = None
    explanation: str = Field(min_length=1)


class UnifiedImpactAnalysisResult(CanonicalContext):
    """Phase 5.4 unified analysis: change summary + impact + optional scope."""

    analysis_id: str = Field(min_length=1)
    schema_version: Literal["5.4"] = "5.4"
    status: ImpactAnalysisStatus
    analyzed_at: datetime
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    pull_request_id: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    task_id: str | None = None

    change_summary: BaseHeadChangeSummary
    impact: RepositoryImpactAnalysisResult
    findings: list[ImpactFinding] = Field(default_factory=list)
    traversal: TraversalReport
    scope: TaskScopeComparisonResult | None = None

    base_extraction_id: str | None = None
    head_extraction_id: str | None = None
    head_dependency_graph: DependencyGraph | None = None
    base_extraction: DependencyExtractionResult | None = None
    head_extraction: DependencyExtractionResult | None = None

    unresolved_dependencies: list[UnresolvedDependencyNote] = Field(
        default_factory=list
    )
    # Ephemeral base/head sources and the base graph, for deterministic risk facts.
    # Excluded from serialized payloads.
    base_sources: dict[str, str] = Field(default_factory=dict, exclude=True)
    head_sources: dict[str, str] = Field(default_factory=dict, exclude=True)
    base_dependency_graph: DependencyGraph | None = Field(default=None, exclude=True)
    # Other open pull requests in this repository: number -> path -> head source.
    other_open_pr_sources: dict[str, dict[str, str]] = Field(default_factory=dict, exclude=True)
    coverage: ImpactCoverage
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


def _rebuild_scope_evidence_forward_refs() -> None:
    """Resolve additive Module 6 types without import cycles at class body time."""
    from app.change_intelligence.schemas.scope_evidence import ScopeEvidenceSpine
    from app.change_intelligence.schemas.semantic_scope import SemanticScopeAnalysis

    TaskScopeComparisonResult.model_rebuild(
        _types_namespace={
            "ScopeEvidenceSpine": ScopeEvidenceSpine,
            "SemanticScopeAnalysis": SemanticScopeAnalysis,
        }
    )


_rebuild_scope_evidence_forward_refs()
