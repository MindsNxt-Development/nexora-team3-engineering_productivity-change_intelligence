"""Phase 8.1 — structured evidence spine for Module 6 scope comparison.

Evidence only. Does not encode fulfilment judgments or change Module 5/6
classifications. Lexical requirement↔file associations are preserved as
overlap evidence, never as proof of implementation.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    ChangeClassification,
    EvidenceCertainty,
    EvidenceReference,
    RequirementKind,
    RequirementSourceKind,
    TaskInformationGap,
)
from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.impact import (
    DependencyPathHop,
    ImpactCoverageGap,
    ImpactEffectKind,
    ImpactRelationshipKind,
)
from app.change_intelligence.schemas.repository_impact import (
    SymbolRevisionChangeKind,
    TraversalReport,
    UnresolvedDependencyNote,
)
from app.change_intelligence.schemas.repository_intelligence import RepositoryIntelligence
from app.change_intelligence.schemas.requirement_evidence import RequirementEvidencePackage


class ScopeEvidenceOrigin(StrEnum):
    """How the evidence was obtained relative to the source artefact."""

    DIRECT = "direct"
    DERIVED = "derived"
    INDIRECT = "indirect"
    ABSENT = "absent"


class ScopeEvidenceKind(StrEnum):
    TASK_FIELD = "task_field"
    REQUIREMENT = "requirement"
    TASK_GAP = "task_gap"
    FILE_CHANGE = "file_change"
    DIFF = "diff"
    SYMBOL_CHANGE = "symbol_change"
    REQUIREMENT_FILE_LINK = "requirement_file_link"
    DEPENDENCY_RELATION = "dependency_relation"
    COVERAGE_GAP = "coverage_gap"
    UNRESOLVED_DEPENDENCY = "unresolved_dependency"
    TRAVERSAL = "traversal"
    LIMITATION = "limitation"


class ScopeEvidenceReference(CanonicalContext):
    """Traceable pointer from the spine back to a Module 4/5/7 artefact."""

    kind: ScopeEvidenceKind
    origin: ScopeEvidenceOrigin
    source_module: Literal["4", "5", "7"]
    reference: str = Field(min_length=1)
    detail: str | None = None
    path: str | None = None
    requirement_id: str | None = None
    symbol_stable_key: str | None = None
    relationship_kind: str | None = None
    impact_effect: ImpactEffectKind | None = None
    depth: int | None = Field(default=None, ge=0)
    change_kind: str | None = None
    method: str = Field(default="scope_evidence_spine", min_length=1)


class ScopeRequirementEvidence(CanonicalContext):
    requirement_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    kind: RequirementKind
    source_kind: RequirementSourceKind
    provenance: AnalysisFactProvenance
    related_task_ids: list[str] = Field(default_factory=list)


class ScopeTaskEvidence(CanonicalContext):
    task_id: str | None = None
    title: str | None = None
    description: str | None = None
    acceptance_criteria: list[str] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    requirements: list[ScopeRequirementEvidence] = Field(default_factory=list)
    missing_information: list[TaskInformationGap] = Field(default_factory=list)
    ambiguous_information: list[TaskInformationGap] = Field(default_factory=list)
    completeness: Literal["complete", "partial", "insufficient"] | None = None
    summary: str | None = None
    provenance_refs: list[ScopeEvidenceReference] = Field(default_factory=list)


class ScopeFileEvidence(CanonicalContext):
    path: str = Field(min_length=1)
    change_type: str = Field(min_length=1)
    additions: int = Field(ge=0, default=0)
    deletions: int = Field(ge=0, default=0)
    diff_available: bool
    diff_truncated: bool = False
    diff_excerpt: str | None = None
    classification: ChangeClassification
    certainty: EvidenceCertainty
    related_requirement_ids: list[str] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)
    uncertainty_reasons: list[str] = Field(default_factory=list)
    # Lexical Module 5 links are overlap evidence only — not fulfilment.
    requirement_link_basis: Literal["lexical_overlap", "none"] = "none"
    provenance_refs: list[ScopeEvidenceReference] = Field(default_factory=list)


class ScopeRepositoryContext(CanonicalContext):
    """Bounded source snapshot supplied to semantic analysis, never a finding."""

    path: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    kind: Literal["source", "test"]
    content: str = Field(min_length=1)
    truncated: bool = False


class ScopeSymbolEvidence(CanonicalContext):
    stable_key: str = Field(min_length=1)
    change_kind: SymbolRevisionChangeKind
    file_path: str = Field(min_length=1)
    name: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    qualname: str | None = None
    module_id: str | None = None
    explanation: str = Field(min_length=1)
    provenance_refs: list[ScopeEvidenceReference] = Field(default_factory=list)


class ScopeDependencyEvidence(CanonicalContext):
    finding_id: str = Field(min_length=1)
    impacted_path: str = Field(min_length=1)
    changed_path: str | None = None
    relationship_kind: ImpactRelationshipKind
    impact_effect: ImpactEffectKind | None = None
    depth: int | None = Field(default=None, ge=0)
    confidence: str | None = None
    explanation: str = Field(min_length=1)
    dependency_path: list[DependencyPathHop] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    provenance_refs: list[ScopeEvidenceReference] = Field(default_factory=list)


class ScopeEvidenceSpine(CanonicalContext):
    """Aggregated Module 4/5/7 evidence available to Module 6.

    Classifications on files remain the Module 5 decisions already attached to
    the scope result. This object does not reinterpret them.
    """

    schema_version: Literal["8.1"] = "8.1"
    task: ScopeTaskEvidence | None = None
    files: list[ScopeFileEvidence] = Field(default_factory=list)
    # Ephemeral input for Phase 8.2. Excluded from serialized API/report payloads.
    repository_context: list[ScopeRepositoryContext] = Field(
        default_factory=list, exclude=True
    )
    # Ephemeral complete head sources of snapshotted non-test files, for callee bodies.
    head_sources: dict[str, str] = Field(default_factory=dict, exclude=True)
    # Additive repository intelligence (languages, frameworks, capabilities).
    repository_intelligence: RepositoryIntelligence | None = None
    # Phase-2 requirement-driven evidence packages (one per functional requirement).
    requirement_evidence_packages: list[RequirementEvidencePackage] = Field(
        default_factory=list
    )
    symbols: list[ScopeSymbolEvidence] = Field(default_factory=list)
    dependencies: list[ScopeDependencyEvidence] = Field(default_factory=list)
    coverage_gaps: list[ImpactCoverageGap] = Field(default_factory=list)
    unresolved_dependencies: list[UnresolvedDependencyNote] = Field(default_factory=list)
    traversal: TraversalReport | None = None
    cross_links: list[ScopeEvidenceReference] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
