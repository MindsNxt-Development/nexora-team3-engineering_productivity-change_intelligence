"""Internal Phase 5.6.4 test impact mapping orchestration (no HTTP route)."""

from __future__ import annotations

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.test_impact_mapping import map_test_impact
from app.change_intelligence.schemas.test_impact import (
    TestImpactMappingRequest,
    TestImpactMappingResult,
)
from app.change_intelligence.schemas.test_recommendation import TestDiscoveryRequest
from app.change_intelligence.services.test_discovery import TestDiscoveryService
from app.change_intelligence.services.test_relationships import (
    TestRelationshipAnalysisService,
)


class TestImpactMappingService:
    """Compose existing impact, discovery, and relationship services."""

    __test__ = False

    def __init__(
        self,
        impact_service: RepositoryImpactService,
        discovery_service: TestDiscoveryService,
        relationship_service: TestRelationshipAnalysisService,
    ) -> None:
        self._impact = impact_service
        self._discovery = discovery_service
        self._relationships = relationship_service

    async def map_test_impact(
        self, request: TestImpactMappingRequest
    ) -> TestImpactMappingResult:
        impact = await self._impact.analyze(
            repository_id=request.repository_id,
            base_revision=request.base_revision,
            head_revision=request.head_revision,
            include_scope=False,
        )
        discovery = await self._discovery.discover_tests(
            TestDiscoveryRequest(
                repository_id=request.repository_id,
                revision=request.head_revision,
                paths=request.test_paths,
            )
        )
        relationships = await self._relationships.analyze_discovery(discovery)
        return map_test_impact(
            impact=impact,
            discovery=discovery,
            relationships=relationships,
        )
