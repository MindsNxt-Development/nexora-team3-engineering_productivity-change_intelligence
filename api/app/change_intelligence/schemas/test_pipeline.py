"""Phase 5.6.7 — end-to-end test recommendation pipeline contract.

The envelope carries existing stage results. It does not redefine discovery,
relationship, impact, priority, or reliability rules.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.repository_impact import BaseHeadChangeSummary
from app.change_intelligence.schemas.test_impact import TestImpactMappingResult
from app.change_intelligence.schemas.test_prioritization import TestPrioritizationResult
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryResult,
    TestRelationshipAnalysisResult,
)
from app.change_intelligence.schemas.test_reliability import (
    TestReliabilityAssessmentResult,
)


class TestPipelineStatus(StrEnum):
    """Outcome of running the existing stages. Not a new reliability score."""

    __test__ = False

    COMPLETE = "complete"
    PARTIAL = "partial"
    EMPTY = "empty"
    FAILED = "failed"


class PipelineStageReport(CanonicalContext):
    """One stage's existing status, echoed for the final report."""

    __test__ = False

    stage: str = Field(min_length=1)
    status: str = Field(min_length=1)
    result_id: str | None = None
    limitations: list[str] = Field(default_factory=list)


class TestRecommendationPipelineRequest(CanonicalContext):
    __test__ = False

    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    test_paths: list[str] | None = None
    # When set (hybrid live), relationship extraction is limited to these
    # production paths plus discovered test files — never the full inventory.
    extraction_paths: list[str] | None = None
    include_change_summary: bool = True
    run_missing_stages: bool = True
    discovery: TestDiscoveryResult | None = None
    relationships: TestRelationshipAnalysisResult | None = None
    impact_mapping: TestImpactMappingResult | None = None
    recommendations: TestPrioritizationResult | None = None
    change_summary: BaseHeadChangeSummary | None = None


class TestRecommendationPipelineResult(CanonicalContext):
    __test__ = False

    schema_version: Literal["5.6.7"] = "5.6.7"
    result_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: TestPipelineStatus
    analyzed_at: datetime | None = None
    stages: list[PipelineStageReport] = Field(default_factory=list)
    discovery: TestDiscoveryResult | None = None
    relationships: TestRelationshipAnalysisResult | None = None
    impact_mapping: TestImpactMappingResult | None = None
    recommendations: TestPrioritizationResult | None = None
    reliability: TestReliabilityAssessmentResult | None = None
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _failed_needs_limitations(self) -> TestRecommendationPipelineResult:
        if self.status == TestPipelineStatus.FAILED and not self.limitations:
            raise ValueError("FAILED pipeline result requires limitations")
        return self


@runtime_checkable
class TestRecommendationPipeline(Protocol):
    __test__ = False

    async def run(
        self, request: TestRecommendationPipelineRequest
    ) -> TestRecommendationPipelineResult: ...
