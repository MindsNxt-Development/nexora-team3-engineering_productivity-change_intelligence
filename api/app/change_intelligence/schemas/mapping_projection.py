"""Phase 3.2 projected mapping views for the normalized analysis context.

Additive contracts only. Original Phase 1/2 context fields remain authoritative for
provider evidence and automatic resolution; these models describe how review
decisions affect what downstream analysis may use.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.mapping_review import (
    MappingCandidate,
    MappingOverride,
    MappingOriginalAssociation,
    MappingRelationshipType,
    MappingReviewStatus,
    MappingSubjectReferences,
    MappingTargetEntityType,
    ReviewerIdentity,
)


class EffectiveAvailability(StrEnum):
    """Whether downstream analysis may treat the relationship as confirmed."""

    AVAILABLE = "available"
    UNAVAILABLE_PENDING_REVIEW = "unavailable_pending_review"
    UNAVAILABLE_CONFLICT = "unavailable_conflict"
    UNAVAILABLE_UNRESOLVED = "unavailable_unresolved"
    UNAVAILABLE_REJECTED = "unavailable_rejected"
    UNAVAILABLE_STALE_REVIEW = "unavailable_stale_review"


class RelationshipProvenanceKind(StrEnum):
    SOURCE_EVIDENCE = "source_evidence"
    AUTOMATIC_RESOLUTION = "automatic_resolution"
    REVIEW_DECISION = "review_decision"


class EffectiveRelationship(CanonicalContext):
    """The relationship value downstream analysis is permitted to use."""

    target_entity_type: MappingTargetEntityType
    target_entity_id: str = Field(min_length=1)
    provenance: RelationshipProvenanceKind
    mapping_id: str = Field(min_length=1)


class ProjectedReviewDecision(CanonicalContext):
    """Latest human review decision summary (not a substitute for full history)."""

    decision_id: str | None = None
    status: MappingReviewStatus
    reviewer: ReviewerIdentity | None = None
    rationale: str | None = None
    decided_at: datetime | None = None
    override: MappingOverride | None = None
    source_changed_since_review: bool = False
    fingerprint_matches_current_source: bool = True


class ProjectedMappingRelationship(CanonicalContext):
    """One mapping relationship with source, automatic, review, and effective views."""

    mapping_id: str = Field(min_length=1)
    relationship_type: MappingRelationshipType
    subject: MappingSubjectReferences
    source_evidence: MappingOriginalAssociation
    automatic_resolution_status: MappingReviewStatus
    automatic_target_entity_type: MappingTargetEntityType | None = None
    automatic_target_entity_id: str | None = None
    candidates: list[MappingCandidate] = Field(default_factory=list)
    review_decision: ProjectedReviewDecision | None = None
    effective: EffectiveRelationship | None = None
    effective_availability: EffectiveAvailability
    explanation: str = Field(min_length=1)
