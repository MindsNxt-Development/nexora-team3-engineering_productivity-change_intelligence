"""Internal test↔production relationship service — Phase 5.6.3 (no HTTP route)."""

from __future__ import annotations

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.python_parser import (
    DEFAULT_MAX_SOURCE_BYTES,
    ParsedPythonFile,
    parse_snapshot_file,
)
from app.change_intelligence.analysis.test_relationships import (
    build_test_code_relationships,
)
from app.change_intelligence.providers.contracts import RepositorySnapshotProvider
from app.change_intelligence.schemas.repository_snapshot import (
    RepositorySnapshotRequest,
    SnapshotScopeKind,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryRequest,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestFileDiscoveryStatus,
    TestRelationshipAnalysisRequest,
    TestRelationshipAnalysisResult,
)
from app.change_intelligence.services.test_discovery import TestDiscoveryService


class TestRelationshipAnalysisService:
    """Discovery (5.6.2) + dependency extraction (5.3) → static relationships."""

    __test__ = False

    def __init__(
        self,
        snapshot_provider: RepositorySnapshotProvider,
        *,
        discovery_service: TestDiscoveryService | None = None,
        extraction_service: DependencyExtractionService | None = None,
        max_source_bytes: int = DEFAULT_MAX_SOURCE_BYTES,
    ) -> None:
        self._snapshots = snapshot_provider
        self._discovery = discovery_service or TestDiscoveryService(snapshot_provider)
        self._extraction = extraction_service or DependencyExtractionService(
            snapshot_provider
        )
        self._max_source_bytes = max_source_bytes

    async def analyze_relationships(
        self, request: TestRelationshipAnalysisRequest
    ) -> TestRelationshipAnalysisResult:
        discovery = await self._discovery.discover_tests(
            TestDiscoveryRequest(
                repository_id=request.repository_id,
                revision=request.revision,
                paths=request.test_paths,
            )
        )
        return await self.analyze_discovery(discovery)

    async def analyze_discovery(
        self, discovery: TestDiscoveryResult
    ) -> TestRelationshipAnalysisResult:
        """Analyze a supplied 5.6.2 result without running discovery twice."""
        if discovery.status in {
            TestDiscoveryStatus.FAILED,
            TestDiscoveryStatus.EMPTY,
            TestDiscoveryStatus.NOT_IMPLEMENTED,
        }:
            return build_test_code_relationships(discovery=discovery, extraction=None)

        # Full inventory so production modules are present in the module index.
        extraction = await self._extraction.extract(
            repository_id=discovery.repository_id,
            revision=discovery.revision,
        )
        parsed = await self._parse_test_files(discovery)
        return build_test_code_relationships(
            discovery=discovery,
            extraction=extraction,
            parsed_test_files=parsed,
        )

    async def _parse_test_files(
        self, discovery: TestDiscoveryResult
    ) -> dict[str, ParsedPythonFile]:
        paths = sorted(
            tf.path
            for tf in discovery.test_files
            if tf.discovery_status
            in {
                TestFileDiscoveryStatus.DISCOVERED,
                TestFileDiscoveryStatus.PARTIALLY_DISCOVERED,
            }
        )
        if not paths:
            return {}
        snapshot = await self._snapshots.get_snapshot(
            RepositorySnapshotRequest(
                repository_id=discovery.repository_id,
                revision=discovery.revision,
                paths=paths,
                scope=SnapshotScopeKind.SELECTED_PATHS,
            )
        )
        parsed: dict[str, ParsedPythonFile] = {}
        for file_snap in snapshot.files:
            result = parse_snapshot_file(
                file_snap, max_source_bytes=self._max_source_bytes
            )
            if isinstance(result, ParsedPythonFile):
                parsed[result.path] = result
        return parsed
