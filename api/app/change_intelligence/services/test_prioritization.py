"""Internal Phase 5.6.5 recommendation orchestration (no HTTP route)."""

from __future__ import annotations

from app.change_intelligence.analysis.test_prioritization import prioritize_tests
from app.change_intelligence.schemas.test_impact import TestImpactMappingRequest
from app.change_intelligence.schemas.test_prioritization import (
    TestPrioritizationRequest,
    TestPrioritizationResult,
)
from app.change_intelligence.services.test_impact_mapping import (
    TestImpactMappingService,
)


class TestPrioritizationService:
    """Recommend tests from a supplied or existing Phase 5.6.4 mapping result."""

    __test__ = False

    def __init__(self, mapping_service: TestImpactMappingService) -> None:
        self._mapping = mapping_service

    async def recommend(
        self, request: TestPrioritizationRequest
    ) -> TestPrioritizationResult:
        mapping_result = request.mapping_result
        if mapping_result is None:
            mapping_result = await self._mapping.map_test_impact(
                TestImpactMappingRequest(
                    repository_id=request.repository_id,
                    base_revision=request.base_revision,
                    head_revision=request.head_revision,
                    test_paths=request.test_paths,
                )
            )
        return prioritize_tests(
            mapping_result,
            expected_repository_id=request.repository_id,
            expected_base_revision=request.base_revision,
            expected_revision=request.head_revision,
        )
