"""Internal test discovery service — Phase 5.6.2 (no public HTTP route)."""

from __future__ import annotations

from app.change_intelligence.analysis.test_discovery import (
    SnapshotBackedTestDiscoveryProvider,
)
from app.change_intelligence.providers.contracts import RepositorySnapshotProvider
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryProvider,
    TestDiscoveryRequest,
    TestDiscoveryResult,
)


class TestDiscoveryService:
    """Thin service wrapper around ``TestDiscoveryProvider``.

    Keeps discovery independently testable and injectable without a public API.
    """

    __test__ = False

    def __init__(
        self,
        snapshot_provider: RepositorySnapshotProvider,
        *,
        discovery_provider: TestDiscoveryProvider | None = None,
    ) -> None:
        self._provider: TestDiscoveryProvider = (
            discovery_provider
            or SnapshotBackedTestDiscoveryProvider(snapshot_provider)
        )

    @property
    def provider(self) -> TestDiscoveryProvider:
        return self._provider

    async def discover_tests(
        self, request: TestDiscoveryRequest
    ) -> TestDiscoveryResult:
        return await self._provider.discover_tests(request)
