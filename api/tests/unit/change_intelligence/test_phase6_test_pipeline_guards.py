"""Phase 6 guards: failed Module 7 shells stop unscoped impact re-runs; discovery caps."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.change_intelligence.analysis.test_discovery import (
    SnapshotBackedTestDiscoveryProvider,
)
from app.change_intelligence.schemas.impact import ImpactAnalysisStatus
from app.change_intelligence.schemas.repository_impact import (
    TraversalLimits,
    UnifiedImpactAnalysisResult,
)
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryPathInventoryResult,
    RepositorySnapshotResult,
    SnapshotCoverage,
    SnapshotResultStatus,
    SnapshotScopeKind,
)
from app.change_intelligence.schemas.test_pipeline import (
    TestRecommendationPipelineRequest,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestDiscoveryCoverage,
    TestDiscoveryProvenance,
    TestDiscoveryRequest,
    TestDiscoveryResult,
    TestDiscoveryStatus,
    TestRelationshipAnalysisResult,
    TestRelationshipAnalysisStatus,
)
from app.change_intelligence.services.test_pipeline import (
    TestRecommendationPipelineService,
)


@pytest.mark.asyncio
async def test_pipeline_reuses_failed_impact_shell_without_reanalyze() -> None:
    discovery = TestDiscoveryResult(
        discovery_id="disc:1",
        repository_id="github:repository:acme/r",
        revision="h" * 40,
        status=TestDiscoveryStatus.EMPTY,
        analyzed_at=datetime.now(UTC),
        coverage=TestDiscoveryCoverage(
            eligible_paths_considered=0,
            explanation="empty",
        ),
        provenance=[TestDiscoveryProvenance.PATH_INVENTORY],
        limitations=[],
        explanation="empty",
    )
    relationships = TestRelationshipAnalysisResult(
        analysis_id="rel:1",
        repository_id="github:repository:acme/r",
        revision="h" * 40,
        discovery_id="disc:1",
        status=TestRelationshipAnalysisStatus.EMPTY,
        analyzed_at=datetime.now(UTC),
        limitations=[],
        explanation="empty",
    )

    from app.change_intelligence.analysis.impact_service import RepositoryImpactService

    impact_service = RepositoryImpactService(
        MagicMock(), MagicMock(), traversal_limits=TraversalLimits()
    )
    impact_service.analyze = AsyncMock(  # type: ignore[method-assign]
        side_effect=AssertionError("must not re-run unscoped impact")
    )
    failed = impact_service._failed(
        repository_id="github:repository:acme/r",
        base_revision="b" * 40,
        head_revision="h" * 40,
        analyzed_at=datetime.now(UTC),
        explanation="Module 7 failed",
        limitations=["upstream impact failed"],
        pull_request_number=1,
        task_id=None,
    )
    assert isinstance(failed, UnifiedImpactAnalysisResult)
    assert failed.status == ImpactAnalysisStatus.FAILED

    discovery_service = MagicMock()
    discovery_service.discover_tests = AsyncMock(return_value=discovery)
    relationship_service = MagicMock()
    relationship_service.analyze_discovery = AsyncMock(return_value=relationships)
    prioritizer = MagicMock()
    prioritizer.recommend = AsyncMock(return_value=None)
    reliability = MagicMock()
    reliability.assess = AsyncMock(return_value=None)

    pipeline = TestRecommendationPipelineService(
        discovery_service,
        relationship_service,
        impact_service,
        prioritizer,
        reliability,
    )
    result = await pipeline.run(
        TestRecommendationPipelineRequest(
            repository_id="github:repository:acme/r",
            base_revision="b" * 40,
            head_revision="h" * 40,
            run_missing_stages=True,
        ),
        impact=failed,
    )
    assert result is not None
    impact_service.analyze.assert_not_awaited()
    assert result.impact_mapping is not None
    assert result.impact_mapping.status.value == "failed"


@pytest.mark.asyncio
async def test_relationship_analysis_scopes_extraction_when_paths_provided(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.change_intelligence.services import test_relationships as rel_mod
    from app.change_intelligence.services.test_relationships import (
        TestRelationshipAnalysisService,
    )

    discovery = TestDiscoveryResult(
        discovery_id="disc:scoped",
        repository_id="github:repository:acme/r",
        revision="h" * 40,
        status=TestDiscoveryStatus.COMPLETE,
        analyzed_at=datetime.now(UTC),
        coverage=TestDiscoveryCoverage(
            eligible_paths_considered=2,
            explanation="complete",
        ),
        provenance=[TestDiscoveryProvenance.PATH_INVENTORY],
        limitations=[],
        explanation="complete",
    )
    extraction = MagicMock()
    extraction.extract = AsyncMock(return_value=MagicMock())
    sentinel = object()
    monkeypatch.setattr(
        rel_mod,
        "build_test_code_relationships",
        lambda **kwargs: sentinel,
    )
    service = TestRelationshipAnalysisService(
        MagicMock(), extraction_service=extraction
    )
    result = await service.analyze_discovery(
        discovery, extraction_paths=["pkg/a.py", "pkg/b.py"]
    )
    assert result is sentinel
    extraction.extract.assert_awaited()
    kwargs = extraction.extract.await_args.kwargs
    assert kwargs["paths"] is not None
    assert set(kwargs["paths"]) >= {"pkg/a.py", "pkg/b.py"}

    extraction.extract.reset_mock()
    empty = discovery.model_copy(update={"status": TestDiscoveryStatus.EMPTY})
    await service.analyze_discovery(empty, extraction_paths=["pkg/a.py"])
    extraction.extract.assert_not_awaited()


@pytest.mark.asyncio
async def test_discovery_caps_snapshot_candidates() -> None:
    snapshots = MagicMock()
    paths = [f"tests/test_{i}.py" for i in range(120)]
    snapshots.list_paths = AsyncMock(
        return_value=RepositoryPathInventoryResult(
            repository_id="github:repository:acme/r",
            revision="h" * 40,
            status=SnapshotResultStatus.OK,
            paths=paths,
            completeness=InventoryCompleteness.COMPLETE,
        )
    )
    snapshots.get_snapshot = AsyncMock(
        return_value=RepositorySnapshotResult(
            repository_id="github:repository:acme/r",
            revision="h" * 40,
            status=SnapshotResultStatus.OK,
            files=[],
            coverage=SnapshotCoverage(
                repository_id="github:repository:acme/r",
                revision="h" * 40,
                scope=SnapshotScopeKind.SELECTED_PATHS,
                paths_requested=paths[:80],
                paths_returned=[],
                complete_repository_snapshot=False,
            ),
        )
    )
    provider = SnapshotBackedTestDiscoveryProvider(
        snapshots, max_snapshot_candidates=80
    )
    result = await provider.discover_tests(
        TestDiscoveryRequest(
            repository_id="github:repository:acme/r",
            revision="h" * 40,
        )
    )
    request = snapshots.get_snapshot.await_args.args[0]
    assert len(request.paths) == 80
    assert any("capped" in item.lower() for item in result.limitations)
