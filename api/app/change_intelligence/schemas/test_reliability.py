"""Phase 5.6.6 — static coverage, confidence, and reliability contracts.

These assessments describe discovery, relationship, impact-mapping, and
recommendation evidence. They are not measured line coverage, branch coverage,
execution results, or failure probabilities.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.repository_impact import BaseHeadChangeSummary
from app.change_intelligence.schemas.test_impact import (
    TestImpactMappingResult,
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_prioritization import (
    TestPrioritizationResult,
    TestPriorityLabel,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestRecommendationConfidence,
    TestRecommendationPriority,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservationKind,
    TestRelationshipResolutionStatus,
    TestRelationshipScope,
)


class RecommendationReliabilityStatus(StrEnum):
    """Trustworthiness of the whole recommendation result. Not a probability."""

    __test__ = False

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class StaticCompletenessStatus(StrEnum):
    """Completeness of one upstream stage. Separate from recommendation confidence."""

    __test__ = False

    COMPLETE = "complete"
    PARTIAL = "partial"
    EMPTY = "empty"
    FAILED = "failed"
    NOT_PERFORMED = "not_performed"


class RecommendationEvidenceQuality(StrEnum):
    """Shape of the evidence already attached to one recommendation."""

    __test__ = False

    DIRECT_SYMBOL = "direct_symbol"
    DIRECT_MODULE = "direct_module"
    TRANSITIVE = "transitive"
    WEAK = "weak"


class UnmappedChangedTarget(CanonicalContext):
    """A changed production target with no reliable test mapping."""

    __test__ = False

    target_kind: Literal["file", "symbol"]
    path: str = Field(min_length=1)
    symbol_id: str | None = None
    symbol_name: str | None = None
    explanation: str = Field(min_length=1)


class RelationshipObservationReference(CanonicalContext):
    """Compact, traceable observation. Not a second copy of the full record."""

    __test__ = False

    observation_id: str = Field(min_length=1)
    kind: TestRelationshipObservationKind
    scope: TestRelationshipScope
    test_file_path: str = Field(min_length=1)
    test_case_id: str | None = None
    resolution_status: TestRelationshipResolutionStatus
    explanation: str = Field(min_length=1)


class DiscoveryCompletenessAssessment(CanonicalContext):
    __test__ = False

    status: StaticCompletenessStatus
    upstream_status: TestDiscoveryStatus | None = None
    discovery_id: str | None = None
    eligible_paths_considered: int = Field(default=0, ge=0)
    test_files_discovered: int = Field(default=0, ge=0)
    test_cases_discovered: int = Field(default=0, ge=0)
    unsupported_files: int = Field(default=0, ge=0)
    unavailable_files: int = Field(default=0, ge=0)
    parse_failures: int = Field(default=0, ge=0)
    partially_discovered_files: int = Field(default=0, ge=0)
    truncated_paths: list[str] = Field(default_factory=list)
    unsupported_paths: list[str] = Field(default_factory=list)
    unavailable_paths: list[str] = Field(default_factory=list)
    parse_failed_paths: list[str] = Field(default_factory=list)
    files_without_test_cases: list[str] = Field(default_factory=list)
    unsupported_framework_paths: list[str] = Field(default_factory=list)
    inventory_complete: bool = False
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class RelationshipCompletenessAssessment(CanonicalContext):
    __test__ = False

    status: StaticCompletenessStatus
    upstream_status: TestRelationshipAnalysisStatus | None = None
    analysis_id: str | None = None
    test_cases_considered: int = Field(default=0, ge=0)
    test_cases_with_relationships: int = Field(default=0, ge=0)
    test_cases_without_relationships: int = Field(default=0, ge=0)
    unresolved_observations: int = Field(default=0, ge=0)
    ambiguous_observations: int = Field(default=0, ge=0)
    dynamic_observations: int = Field(default=0, ge=0)
    file_level_observations: int = Field(default=0, ge=0)
    class_level_observations: int = Field(default=0, ge=0)
    external_or_stdlib_observations: int = Field(default=0, ge=0)
    analysis_performed: bool = False
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class ImpactMappingCompletenessAssessment(CanonicalContext):
    __test__ = False

    status: StaticCompletenessStatus
    upstream_status: TestImpactMappingStatus | None = None
    result_id: str | None = None
    direct_mappings: int = Field(default=0, ge=0)
    transitive_mappings: int = Field(default=0, ge=0)
    missing_dependency_paths: int = Field(default=0, ge=0)
    repository_inventory_incomplete: bool = False
    traversal_incomplete: bool = False
    change_summary_supplied: bool = False
    unmapped_changed_files: list[str] = Field(default_factory=list)
    unmapped_changed_symbols: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class RecommendationConfidenceAssessment(CanonicalContext):
    """Read-only view of one Phase 5.6.5 recommendation."""

    __test__ = False

    recommendation_id: str = Field(min_length=1)
    score: int = Field(ge=0)
    priority: TestRecommendationPriority
    priority_label: TestPriorityLabel
    confidence: TestRecommendationConfidence
    evidence_quality: RecommendationEvidenceQuality
    impact_type: TestImpactType
    distinct_evidence_sites: int = Field(ge=0)
    relevant_observation_ids: list[str] = Field(default_factory=list)
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class TestReliabilityAssessmentRequest(CanonicalContext):
    __test__ = False

    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    discovery: TestDiscoveryResult | None = None
    relationships: TestRelationshipAnalysisResult | None = None
    impact_mapping: TestImpactMappingResult | None = None
    recommendations: TestPrioritizationResult | None = None
    change_summary: BaseHeadChangeSummary | None = None


class TestReliabilityAssessmentResult(CanonicalContext):
    __test__ = False

    schema_version: Literal["5.6.6"] = "5.6.6"
    result_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: RecommendationReliabilityStatus
    analyzed_at: datetime | None = None
    discovery: DiscoveryCompletenessAssessment
    relationships: RelationshipCompletenessAssessment
    impact_mapping: ImpactMappingCompletenessAssessment
    recommendation_assessments: list[RecommendationConfidenceAssessment] = Field(
        default_factory=list
    )
    unmapped_changed_targets: list[UnmappedChangedTarget] = Field(default_factory=list)
    unresolved_observations: list[RelationshipObservationReference] = Field(
        default_factory=list
    )
    ambiguous_observations: list[RelationshipObservationReference] = Field(
        default_factory=list
    )
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    applied_caps: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _status_rules(self) -> TestReliabilityAssessmentResult:
        if (
            self.status == RecommendationReliabilityStatus.INSUFFICIENT_EVIDENCE
            and not self.limitations
        ):
            raise ValueError("insufficient evidence requires limitations")
        if (
            self.status == RecommendationReliabilityStatus.HIGH
            and not self.recommendation_assessments
        ):
            raise ValueError("high reliability requires recommendation assessments")
        return self


@runtime_checkable
class TestReliabilityAssessor(Protocol):
    __test__ = False

    async def assess(
        self, request: TestReliabilityAssessmentRequest
    ) -> TestReliabilityAssessmentResult: ...
