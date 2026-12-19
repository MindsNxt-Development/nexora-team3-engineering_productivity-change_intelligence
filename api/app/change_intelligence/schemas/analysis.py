"""Phase 4 Task Understanding and Code Change Analysis contracts.

Deterministic, evidence-backed outputs. Not merge readiness, risk, or correctness proofs.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext, SourceSystem
from app.change_intelligence.schemas.mapping_projection import (
    EffectiveAvailability,
    RelationshipProvenanceKind,
)


class AnalysisStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNRESOLVED_MAPPING = "unresolved_mapping"
    INCOMPLETE_TASK_CONTEXT = "incomplete_task_context"
    FAILED = "failed"


class RequirementKind(StrEnum):
    EXPLICIT = "explicit"
    DERIVED = "derived"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"


class RequirementSourceKind(StrEnum):
    TITLE = "title"
    DESCRIPTION = "description"
    ACCEPTANCE_CRITERION = "acceptance_criterion"
    # Deterministic inference from title/description when AC list is empty.
    INFERRED_FROM_TASK = "inferred_from_task"
    SUBTASK = "subtask"
    PROJECT = "project"
    DEPENDENCY = "dependency"
    REPOSITORY_ASSOCIATION = "repository_association"
    ASSIGNMENT = "assignment"


class ChangeClassification(StrEnum):
    IN_SCOPE = "in_scope"
    OUT_OF_SCOPE = "out_of_scope"
    PARTIALLY_IN_SCOPE = "partially_in_scope"
    UNCERTAIN = "uncertain"


class OverallScopeClassification(StrEnum):
    IN_SCOPE = "in_scope"
    OUT_OF_SCOPE = "out_of_scope"
    PARTIALLY_IN_SCOPE = "partially_in_scope"
    UNCERTAIN = "uncertain"
    UNRESOLVED = "unresolved"
    INCOMPLETE = "incomplete"


class EvidenceCertainty(StrEnum):
    """Qualitative certainty only — not a percentage score."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class DiffCompleteness(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    EMPTY = "empty"


class AnalysisFactProvenance(CanonicalContext):
    source_system: SourceSystem | None = None
    source_record_ids: list[str] = Field(default_factory=list)
    field_name: str | None = None
    method: str = Field(min_length=1)
    explanation: str | None = None


class StructuredRequirement(CanonicalContext):
    requirement_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    kind: RequirementKind
    source_kind: RequirementSourceKind
    provenance: AnalysisFactProvenance
    related_task_ids: list[str] = Field(default_factory=list)


class TaskInformationGap(CanonicalContext):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    field_name: str | None = None


class TaskUnderstandingResult(CanonicalContext):
    task_id: str = Field(min_length=1)
    source: Literal[SourceSystem.TEAM2] = SourceSystem.TEAM2
    title: str = Field(min_length=1)
    description: str | None = None
    status: str = Field(min_length=1)
    project_id: str | None = None
    project_name: str | None = None
    parent_task_id: str | None = None
    subtask_ids: list[str] = Field(default_factory=list)
    subtask_titles: list[str] = Field(default_factory=list)
    dependency_task_ids: list[str] = Field(default_factory=list)
    repository_ids: list[str] = Field(default_factory=list)
    assignee_employee_id: str | None = None
    created_by_employee_id: str | None = None
    requirements: list[StructuredRequirement] = Field(default_factory=list)
    acceptance_criteria: list[StructuredRequirement] = Field(default_factory=list)
    allowed_paths: list[str] = Field(default_factory=list)
    missing_information: list[TaskInformationGap] = Field(default_factory=list)
    ambiguous_information: list[TaskInformationGap] = Field(default_factory=list)
    completeness: Literal["complete", "partial", "insufficient"] = "partial"
    summary: str = Field(min_length=1)
    analyzed_at: datetime


class ChangeType(StrEnum):
    ADDED = "added"
    MODIFIED = "modified"
    REMOVED = "removed"
    RENAMED = "renamed"
    UNKNOWN = "unknown"


class EvidenceReference(CanonicalContext):
    kind: str = Field(min_length=1)
    reference: str = Field(min_length=1)
    detail: str | None = None


class FileChangeAnalysis(CanonicalContext):
    path: str = Field(min_length=1)
    change_type: ChangeType
    additions: int = Field(ge=0)
    deletions: int = Field(ge=0)
    diff_available: bool
    diff_truncated: bool = False
    # Phase 8.1 additive — bounded provider patch text for Module 6 evidence.
    diff_excerpt: str | None = None
    classification: ChangeClassification
    explanation: str = Field(min_length=1)
    related_requirement_ids: list[str] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)
    certainty: EvidenceCertainty
    uncertainty_reasons: list[str] = Field(default_factory=list)


class ChangeSummary(CanonicalContext):
    total_files_changed: int = Field(ge=0)
    added_files: int = Field(ge=0)
    modified_files: int = Field(ge=0)
    removed_files: int = Field(ge=0)
    renamed_files: int = Field(ge=0)
    unknown_files: int = Field(ge=0)
    files_with_diff: int = Field(ge=0)
    files_without_diff: int = Field(ge=0)
    diff_completeness: DiffCompleteness
    commit_count: int = Field(ge=0)
    contributor_logins: list[str] = Field(default_factory=list)
    summary: str = Field(min_length=1)


class RequirementCoverage(CanonicalContext):
    requirement_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    demonstrably_covered: bool
    supporting_paths: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class MappingAssociationSummary(CanonicalContext):
    mapping_id: str = Field(min_length=1)
    task_id: str | None = None
    effective_availability: EffectiveAvailability
    provenance: RelationshipProvenanceKind | None = None
    usable: bool
    explanation: str = Field(min_length=1)


class OverallAnalysis(CanonicalContext):
    overall_scope_classification: OverallScopeClassification
    requirements_covered: list[RequirementCoverage] = Field(default_factory=list)
    requirements_not_demonstrably_covered: list[RequirementCoverage] = Field(
        default_factory=list
    )
    in_scope_paths: list[str] = Field(default_factory=list)
    out_of_scope_paths: list[str] = Field(default_factory=list)
    partially_related_paths: list[str] = Field(default_factory=list)
    uncertain_paths: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    summary: str = Field(min_length=1)


class CodeChangeAnalysisResult(CanonicalContext):
    analysis_id: str = Field(min_length=1)
    schema_version: str = "4.0"
    status: AnalysisStatus
    analyzed_at: datetime
    repository_id: str = Field(min_length=1)
    pull_request_id: str = Field(min_length=1)
    pull_request_number: int = Field(ge=1)
    task_id: str | None = None
    mapping: MappingAssociationSummary | None = None
    task_understanding: TaskUnderstandingResult | None = None
    change_summary: ChangeSummary
    file_analyses: list[FileChangeAnalysis] = Field(default_factory=list)
    overall: OverallAnalysis
    source_references: list[str] = Field(default_factory=list)


class CodeChangeAnalysisResponse(CanonicalContext):
    """One or more per-task analyses for a PR, plus unresolved mapping cases."""

    repository_id: str
    pull_request_number: int
    pull_request_id: str
    analyzed_at: datetime
    analyses: list[CodeChangeAnalysisResult] = Field(default_factory=list)
    unresolved_mappings: list[MappingAssociationSummary] = Field(default_factory=list)
    status: AnalysisStatus
    explanation: str = Field(min_length=1)
