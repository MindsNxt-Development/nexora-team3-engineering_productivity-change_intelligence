"""Phase 6 defect: impact must not re-fetch the full inventory for content maps."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.schemas.dependency_extraction import (
    DependencyExtractionResult,
    ExtractionCoverage,
    ExtractionStatus,
)
from app.change_intelligence.schemas.repository_impact import TraversalLimits
from app.change_intelligence.schemas.repository_snapshot import (
    InventoryCompleteness,
    RepositoryPathInventoryResult,
    RepositorySnapshotResult,
    SnapshotCoverage,
    SnapshotResultStatus,
    SnapshotScopeKind,
)


@pytest.mark.asyncio
async def test_analyze_reuses_extraction_paths_instead_of_full_inventory() -> None:
    snapshots = MagicMock()
    snapshots.list_paths = AsyncMock(
        return_value=RepositoryPathInventoryResult(
            repository_id="github:repository:acme/r",
            revision="a" * 40,
            status=SnapshotResultStatus.OK,
            paths=[f"pkg/mod_{i}.py" for i in range(1000)],
            completeness=InventoryCompleteness.COMPLETE,
        )
    )
    snapshots.get_snapshot = AsyncMock(
        return_value=RepositorySnapshotResult(
            repository_id="github:repository:acme/r",
            revision="a" * 40,
            status=SnapshotResultStatus.OK,
            files=[],
            coverage=SnapshotCoverage(
                repository_id="github:repository:acme/r",
                revision="a" * 40,
                scope=SnapshotScopeKind.SELECTED_PATHS,
                paths_requested=["pkg/mod_0.py"],
                paths_returned=[],
                complete_repository_snapshot=False,
            ),
        )
    )

    extraction = MagicMock()
    analyzed = [f"pkg/mod_{i}.py" for i in range(3)]

    async def _extract(*, repository_id, revision, paths=None):
        return DependencyExtractionResult(
            extraction_id=f"ext:{revision[:8]}",
            status=ExtractionStatus.PARTIAL,
            analyzed_at=datetime.now(UTC),
            repository_id=repository_id,
            revision=revision,
            analyzed_files=analyzed,
            skipped_files=[],
            coverage=ExtractionCoverage(
                repository_id=repository_id,
                revision=revision,
                inventory_path_count=1000,
                python_files_discovered=analyzed,
                python_files_parsed=analyzed,
                complete_repository_analysis=False,
                limitations=["truncated for test"],
            ),
            explanation="test extraction",
            dependency_graph=None,
        )

    extraction.extract = AsyncMock(side_effect=_extract)

    service = RepositoryImpactService(
        snapshots,
        extraction,
        traversal_limits=TraversalLimits(max_depth=1, max_nodes=10),
    )
    result = await service.analyze(
        repository_id="github:repository:acme/r",
        base_revision="a" * 40,
        head_revision="b" * 40,
    )
    assert result is not None
    # Content snapshots must request the extraction-scoped paths, not 1000 files.
    assert snapshots.get_snapshot.await_count >= 2
    for call in snapshots.get_snapshot.await_args_list:
        request = call.args[0]
        assert set(request.paths) <= set(analyzed)
        assert len(request.paths) < 1000
    assert any(
        "extraction path set" in item.lower() or "limited to the extraction" in item.lower()
        for item in result.limitations
    )


@pytest.mark.asyncio
async def test_load_content_maps_skips_inventory_when_paths_provided() -> None:
    snapshots = MagicMock()
    snapshots.list_paths = AsyncMock(
        side_effect=AssertionError("list_paths must not run when paths are provided")
    )
    snapshots.get_snapshot = AsyncMock(
        return_value=RepositorySnapshotResult(
            repository_id="github:repository:acme/r",
            revision="a" * 40,
            status=SnapshotResultStatus.OK,
            files=[],
            coverage=SnapshotCoverage(
                repository_id="github:repository:acme/r",
                revision="a" * 40,
                scope=SnapshotScopeKind.SELECTED_PATHS,
                paths_requested=["pkg/a.py"],
                paths_returned=[],
                complete_repository_snapshot=False,
            ),
        )
    )
    service = RepositoryImpactService(snapshots, MagicMock())
    maps = await service._load_content_maps(
        repository_id="github:repository:acme/r",
        base_revision="a" * 40,
        head_revision="b" * 40,
        paths=["pkg/a.py"],
    )
    assert maps["base_content"] == {}
    assert snapshots.list_paths.await_count == 0
    assert snapshots.get_snapshot.await_count == 2
