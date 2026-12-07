"""Phase 5.6.5 — deterministic test recommendation and prioritization contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.test_impact import (
    TestImpactMappingResult,
    TestImpactMappingStatus,
    TestImpactType,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestRecommendationConfidence,
    TestRecommendationPriority,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservation,
    TestRelationshipScope,
)


class TestPriorityLabel(StrEnum):
    __test__ = False

    CRITICAL = "Critical"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class TestPrioritizationStatus(StrEnum):
    __test__ = False

    COMPLETE = "complete"
    PARTIAL = "partial"
    EMPTY = "empty"
    FAILED = "failed"


class TestRecommendationScoreComponent(CanonicalContext):
    """One deduplicated evidence category contributing to a recommendation."""

    __test__ = False

    relationship_type: TestCodeRelationshipType
    impact_type: TestImpactType
    points: int = Field(ge=0)
    evidence_count: int = Field(ge=1)
    selected: bool = False
    explanation: str = Field(min_length=1)


class PrioritizedTestRecommendation(CanonicalContext):
    """One test scope recommended for a proposed change."""

    __test__ = False

    recommendation_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    test_file_id: str = Field(min_length=1)
    test_file_path: str = Field(min_length=1)
    test_case_id: str | None = None
    test_name: str | None = None
    test_qualname: str | None = None
    scope: TestRelationshipScope
    score: int = Field(ge=0)
    priority: TestRecommendationPriority
    priority_label: TestPriorityLabel
    impact_type: TestImpactType
    changed_paths: list[str] = Field(default_factory=list)
    changed_symbols: list[str] = Field(default_factory=list)
    relationship_types: list[TestCodeRelationshipType] = Field(default_factory=list)
    relationship_ids: list[str] = Field(default_factory=list)
    mapping_ids: list[str] = Field(default_factory=list)
    confidence: TestRecommendationConfidence
    score_components: list[TestRecommendationScoreComponent] = Field(default_factory=list)
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    score_explanation: str = Field(min_length=1)
    priority_explanation: str = Field(min_length=1)
    explanation: str = Field(min_length=1)
    limitations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _scope_rules(self) -> PrioritizedTestRecommendation:
        if self.scope == TestRelationshipScope.FILE and self.test_case_id is not None:
            raise ValueError("file-scope recommendations must not set test_case_id")
        if self.scope != TestRelationshipScope.FILE and self.test_case_id is None:
            raise ValueError("test/class-scope recommendations require test_case_id")
        if self.confidence == TestRecommendationConfidence.NONE:
            raise ValueError("confident recommendations cannot have confidence none")
        return self


class TestPrioritizationCoverage(CanonicalContext):
    """Recommendation completeness — not measured or executed coverage."""

    __test__ = False

    discovery_status: TestDiscoveryStatus | None = None
    relationship_status: TestRelationshipAnalysisStatus | None = None
    impact_mapping_status: TestImpactMappingStatus | None = None
    repository_inventory_incomplete: bool = False
    traversal_incomplete: bool = False
    missing_dependency_paths: int = Field(default=0, ge=0)
    recommendations_emitted: int = Field(default=0, ge=0)
    unranked_observations: int = Field(default=0, ge=0)
    mappings_considered: int = Field(default=0, ge=0)
    mappings_recommended: int = Field(default=0, ge=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(
        default=(
            "Counts describe recommendation completeness only — not test "
            "execution, failure prediction, or measured code coverage"
        ),
        min_length=1,
    )


class TestPrioritizationRequest(CanonicalContext):
    __test__ = False

    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    test_paths: list[str] | None = None
    mapping_result: TestImpactMappingResult | None = None
    explanation: str | None = None


class TestPrioritizationResult(CanonicalContext):
    __test__ = False

    schema_version: Literal["5.6.5"] = "5.6.5"
    result_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: TestPrioritizationStatus
    analyzed_at: datetime | None = None
    impact_mapping_id: str | None = None
    recommendations: list[PrioritizedTestRecommendation] = Field(default_factory=list)
    unranked_observations: list[TestRelationshipObservation] = Field(
        default_factory=list
    )
    coverage: TestPrioritizationCoverage = Field(
        default_factory=TestPrioritizationCoverage
    )
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _status_rules(self) -> TestPrioritizationResult:
        if self.status == TestPrioritizationStatus.FAILED and not self.limitations:
            raise ValueError("FAILED prioritization requires limitations")
        if self.status == TestPrioritizationStatus.EMPTY and (
            self.recommendations or self.unranked_observations
        ):
            raise ValueError("EMPTY prioritization forbids children")
        if self.status == TestPrioritizationStatus.COMPLETE and not self.recommendations:
            raise ValueError("zero recommendations must use EMPTY, PARTIAL, or FAILED")
        return self


@runtime_checkable
class TestRecommendationPrioritizer(Protocol):
    __test__ = False

    async def recommend(
        self, request: TestPrioritizationRequest
    ) -> TestPrioritizationResult: ...
