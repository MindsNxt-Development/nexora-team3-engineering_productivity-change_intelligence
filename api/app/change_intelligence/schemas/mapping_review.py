"""Phase 3 mapping-review contracts owned exclusively by Change Intelligence.

These models never mutate provider source records. Human decisions are stored
separately from automatic associations and retain full audit history.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.change_intelligence.schemas.context import (
    CanonicalContext,
    SourceSystem,
    TaskAssociationContext,
    TaskReferenceContext,
)


class MappingRelationshipType(StrEnum):
    PULL_REQUEST_TASK = "pull_request_task"
    PULL_REQUEST_PROJECT = "pull_request_project"
    PULL_REQUEST_REPOSITORY = "pull_request_repository"
    COMMIT_TASK = "commit_task"
    EMPLOYEE_TASK_ASSIGNMENT = "employee_task_assignment"


class MappingReviewStatus(StrEnum):
    CONFIRMED_AUTOMATICALLY = "confirmed_automatically"
    PENDING_REVIEW = "pending_review"
    CONFIRMED_BY_REVIEWER = "confirmed_by_reviewer"
    REJECTED_BY_REVIEWER = "rejected_by_reviewer"
    CONFLICT_REQUIRING_REVIEW = "conflict_requiring_review"
    UNRESOLVED = "unresolved"


class MappingDecisionAction(StrEnum):
    SYSTEM_SEED = "system_seed"
    CONFIRM = "confirm"
    REJECT = "reject"
    CORRECT = "correct"
    REOPEN = "reopen"


class MappingTargetEntityType(StrEnum):
    TASK = "task"
    PROJECT = "project"
    REPOSITORY = "repository"
    EMPLOYEE = "employee"
    NONE = "none"


class ReviewerAuthenticity(StrEnum):
    """No product auth exists yet; only an explicit development/test identity is allowed."""

    DEVELOPMENT_TEST = "development_test"


class ReviewerIdentity(CanonicalContext):
    reviewer_id: str = Field(min_length=1, max_length=128)
    display_name: str = Field(min_length=1, max_length=256)
    authenticity: ReviewerAuthenticity = ReviewerAuthenticity.DEVELOPMENT_TEST

    @field_validator("authenticity")
    @classmethod
    def require_development_test(cls, value: ReviewerAuthenticity) -> ReviewerAuthenticity:
        if value != ReviewerAuthenticity.DEVELOPMENT_TEST:
            raise ValueError(
                "Only authenticity='development_test' is supported until CI authentication exists."
            )
        return value


class MappingSourceProvenance(CanonicalContext):
    source_systems: list[SourceSystem] = Field(default_factory=list)
    source_record_ids: list[str] = Field(default_factory=list)
    method: str = Field(min_length=1)
    explanation: str | None = None


class MappingCandidate(CanonicalContext):
    candidate_id: str = Field(min_length=1)
    target_entity_type: MappingTargetEntityType
    target_entity_id: str | None = None
    provenance: MappingSourceProvenance
    explanation: str = Field(min_length=1)
    is_automatic_suggestion: bool = True


class MappingOverride(CanonicalContext):
    """Human-selected association that never rewrites provider source data."""

    override_id: str = Field(min_length=1)
    mapping_id: str = Field(min_length=1)
    relationship_type: MappingRelationshipType
    target_entity_type: MappingTargetEntityType
    target_entity_id: str | None = None
    reviewer: ReviewerIdentity
    rationale: str = Field(min_length=1)
    created_at: datetime
    decision_id: str = Field(min_length=1)


class MappingDecision(CanonicalContext):
    decision_id: str = Field(min_length=1)
    mapping_id: str = Field(min_length=1)
    action: MappingDecisionAction
    previous_status: MappingReviewStatus | None = None
    new_status: MappingReviewStatus
    previous_decision_id: str | None = None
    selected_candidate_id: str | None = None
    corrected_target_entity_type: MappingTargetEntityType | None = None
    corrected_target_entity_id: str | None = None
    reviewer: ReviewerIdentity | None = None
    rationale: str | None = None
    reopen_reason: str | None = None
    source_identifiers: list[str] = Field(default_factory=list)
    source_fingerprint: str = Field(min_length=1)
    decided_at: datetime


class MappingSubjectReferences(CanonicalContext):
    repository_id: str | None = None
    pull_request_id: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    commit_sha: str | None = None
    project_id: str | None = None
    task_id: str | None = None
    employee_id: str | None = None


class MappingOriginalAssociation(CanonicalContext):
    """Immutable snapshot of the automatic/source association at seed or refresh time."""

    status: str = Field(min_length=1)
    method: str | None = None
    task_id: str | None = None
    project_id: str | None = None
    repository_id: str | None = None
    employee_id: str | None = None
    candidate_source_ids: list[str] = Field(default_factory=list)
    pull_request_references: list[TaskReferenceContext] = Field(default_factory=list)
    branch_references: list[TaskReferenceContext] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    association: TaskAssociationContext | None = None


class MappingReviewItem(CanonicalContext):
    mapping_id: str = Field(min_length=1)
    relationship_type: MappingRelationshipType
    status: MappingReviewStatus
    subject: MappingSubjectReferences
    original_association: MappingOriginalAssociation
    candidates: list[MappingCandidate] = Field(default_factory=list)
    current_override: MappingOverride | None = None
    latest_decision_id: str | None = None
    source_fingerprint: str = Field(min_length=1)
    source_changed_since_review: bool = False
    automatic_confirmed: bool = False
    version: int = Field(default=1, ge=1)
    created_at: datetime
    updated_at: datetime


class MappingDecisionHistoryEntry(CanonicalContext):
    decision: MappingDecision
    original_association_snapshot: MappingOriginalAssociation
    previous_override: MappingOverride | None = None
    new_override: MappingOverride | None = None


class MappingReviewListResponse(CanonicalContext):
    items: list[MappingReviewItem] = Field(default_factory=list)
    total: int = Field(ge=0)
    storage: Literal["in_memory_dev", "postgresql"] = "in_memory_dev"


class MappingReviewDetailResponse(CanonicalContext):
    item: MappingReviewItem
    history: list[MappingDecisionHistoryEntry] = Field(default_factory=list)
    storage: Literal["in_memory_dev", "postgresql"] = "in_memory_dev"


class MappingDecisionHistoryResponse(CanonicalContext):
    mapping_id: str
    entries: list[MappingDecisionHistoryEntry] = Field(default_factory=list)
    storage: Literal["in_memory_dev", "postgresql"] = "in_memory_dev"


class MappingDecisionConcurrencyFields(CanonicalContext):
    """Optional optimistic-concurrency and idempotency controls (Phase 3.1)."""

    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class ConfirmMappingRequest(MappingDecisionConcurrencyFields):
    reviewer: ReviewerIdentity
    candidate_id: str = Field(min_length=1)
    rationale: str = Field(min_length=1, max_length=2000)


class RejectMappingRequest(MappingDecisionConcurrencyFields):
    reviewer: ReviewerIdentity
    candidate_id: str | None = None
    rationale: str = Field(min_length=1, max_length=2000)


class CorrectMappingRequest(MappingDecisionConcurrencyFields):
    reviewer: ReviewerIdentity
    target_entity_type: MappingTargetEntityType
    target_entity_id: str = Field(min_length=1)
    rationale: str = Field(min_length=1, max_length=2000)
    candidate_id: str | None = None

    @model_validator(mode="after")
    def reject_none_target(self) -> CorrectMappingRequest:
        if self.target_entity_type == MappingTargetEntityType.NONE:
            raise ValueError("Correction requires a concrete target_entity_type.")
        return self


class ReopenMappingRequest(MappingDecisionConcurrencyFields):
    reviewer: ReviewerIdentity
    rationale: str = Field(min_length=1, max_length=2000)
    reopen_reason: str = Field(min_length=1, max_length=2000)
