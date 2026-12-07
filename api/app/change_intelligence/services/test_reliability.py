"""Internal Phase 5.6.6 reliability assessment (no HTTP route)."""

from __future__ import annotations

from app.change_intelligence.analysis.test_reliability import assess_test_reliability
from app.change_intelligence.schemas.test_prioritization import TestPrioritizationRequest
from app.change_intelligence.schemas.test_reliability import (
    TestReliabilityAssessmentRequest,
    TestReliabilityAssessmentResult,
)
from app.change_intelligence.services.test_prioritization import (
    TestPrioritizationService,
)


class TestReliabilityAssessmentService:
    """Assess supplied Phase 5.6.2–5.6.5 results without rerunning them."""

    __test__ = False

    def __init__(self, prioritizer: TestPrioritizationService | None = None) -> None:
        self._prioritizer = prioritizer

    async def assess(
        self, request: TestReliabilityAssessmentRequest
    ) -> TestReliabilityAssessmentResult:
        recommendations = request.recommendations
        if (
            recommendations is None
            and request.impact_mapping is not None
            and self._prioritizer is not None
        ):
            recommendations = await self._prioritizer.recommend(
                TestPrioritizationRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    mapping_result=request.impact_mapping,
                )
            )
        return assess_test_reliability(
            repository_id=request.repository_id,
            base_revision=request.base_revision,
            head_revision=request.head_revision,
            discovery=request.discovery,
            relationships=request.relationships,
            impact_mapping=request.impact_mapping,
            recommendations=recommendations,
            change_summary=request.change_summary,
        )
