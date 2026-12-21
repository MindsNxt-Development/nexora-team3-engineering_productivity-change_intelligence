"""Phase 5.3.7 end-to-end pipeline integration and regression checks."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.api.dependencies import (
    get_dependency_extraction_service,
    get_repository_snapshot_provider,
)
from app.change_intelligence.api.router import router as ci_router
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_ALPHA_MOD_A,
    PATH_ALPHA_MOD_B,
    PATH_CONFIG_YML,
    PATH_FEATURES_BROKEN,
    PATH_FEATURES_CONDITIONAL,
    PATH_FEATURES_EXTERNAL,
    PATH_FEATURES_MISSING,
    PATH_FEATURES_TYPED,
    PATH_LOGO_BIN,
    PATH_SERVICES_BILLING,
    PATH_TRUNCATED,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.dependency_graph import (
    GraphEdgeResolutionStatus,
    GraphEdgeType,
)
from app.change_intelligence.schemas.impact import ImportClassification
from app.change_intelligence.schemas.repository_snapshot import (
    RepositorySnapshotRequest,
    SnapshotScopeKind,
)


@pytest.fixture
def service() -> DependencyExtractionService:
    return DependencyExtractionService(MockRepositorySnapshotProvider())


@pytest.mark.asyncio
async def test_full_pipeline_classifications_coverage_and_graph(
    service: DependencyExtractionService,
) -> None:
    result = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )

    assert result.modules
    assert result.symbols
    assert result.imports
    assert result.symbol_references
    assert result.dependency_graph is not None
    assert result.coverage.complete_repository_analysis is False

    # Coverage reflects skipped / failed files.
    assert PATH_TRUNCATED in result.coverage.truncated_files
    assert PATH_FEATURES_BROKEN in result.coverage.syntax_error_files
    assert PATH_CONFIG_YML in result.coverage.unsupported_files
    assert PATH_LOGO_BIN in result.coverage.binary_files

    classifications = {item.classification for item in result.imports}
    assert ImportClassification.INTERNAL_RESOLVED in classifications
    assert ImportClassification.STDLIB in classifications
    assert ImportClassification.EXTERNAL in classifications
    assert ImportClassification.UNRESOLVED in classifications

    external = [
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_EXTERNAL
        and item.imported_module == "requests"
    ]
    assert external and external[0].classification == ImportClassification.EXTERNAL

    missing = [
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_MISSING
    ]
    # Not found anywhere in the complete repository tree: external, not an internal gap.
    assert missing and missing[0].classification == ImportClassification.EXTERNAL
    assert missing[0].resolution_method == "not_in_repository"

    typed = [
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_TYPED and item.is_type_checking
    ]
    assert typed
    assert typed[0].classification == ImportClassification.INTERNAL_RESOLVED

    stdlib = [
        item
        for item in result.imports
        if item.from_file == PATH_FEATURES_CONDITIONAL
        and item.imported_module == "json"
    ]
    assert stdlib and stdlib[0].classification == ImportClassification.STDLIB

    graph = result.dependency_graph
    assert graph.revision == SNAPSHOT_HEAD_REVISION
    assert graph.edge_count == len(graph.edges)
    assert all(e.evidence for e in graph.edges)
    assert all(
        e.target_node_id is None
        or e.target_node_id in {n.node_id for n in graph.nodes}
        for e in graph.edges
    )

    # Circular import edges retained both ways.
    a = f"node:module:{SNAPSHOT_HEAD_REVISION}:packages.alpha.mod_a"
    b = f"node:module:{SNAPSHOT_HEAD_REVISION}:packages.alpha.mod_b"
    import_edges = [
        e for e in graph.edges if e.edge_type == GraphEdgeType.MODULE_IMPORT
    ]
    assert any(e.source_node_id == a and e.target_node_id == b for e in import_edges)
    assert any(e.source_node_id == b and e.target_node_id == a for e in import_edges)

    unresolved_edges = [
        e
        for e in graph.edges
        if e.target_node_id is None
        or e.resolution_status != GraphEdgeResolutionStatus.RESOLVED
    ]
    assert unresolved_edges


@pytest.mark.asyncio
async def test_base_head_isolation_and_determinism(
    service: DependencyExtractionService,
) -> None:
    head = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    base = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_BASE_REVISION,
    )
    again = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )

    assert head.revision != base.revision
    assert head.dependency_graph is not None
    assert base.dependency_graph is not None
    assert head.dependency_graph.revision != base.dependency_graph.revision
    assert any(
        item.from_file == PATH_SERVICES_BILLING for item in head.imports
    )
    assert not any(
        item.from_file == PATH_SERVICES_BILLING for item in base.imports
    )

    # Deterministic structural payload (ignore analyzed_at).
    assert again.extraction_id == head.extraction_id
    assert again.imports == head.imports
    assert again.symbols == head.symbols
    assert again.symbol_references == head.symbol_references
    assert again.dependency_graph is not None
    assert again.dependency_graph.model_dump() == head.dependency_graph.model_dump()


@pytest.mark.asyncio
async def test_partial_snapshot_does_not_claim_full_coverage(
    service: DependencyExtractionService,
) -> None:
    partial = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[PATH_ALPHA_MOD_A, PATH_ALPHA_MOD_B, "packages/alpha/__init__.py", "packages/__init__.py"],
    )
    assert partial.coverage.complete_repository_analysis is False
    assert partial.dependency_graph is not None
    provider = MockRepositorySnapshotProvider()
    snap = await provider.get_snapshot(
        RepositorySnapshotRequest(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=SNAPSHOT_HEAD_REVISION,
            paths=[PATH_ALPHA_MOD_A],
            scope=SnapshotScopeKind.SELECTED_PATHS,
        )
    )
    assert snap.coverage.complete_repository_snapshot is False


def test_no_public_extraction_route_and_di_available() -> None:
    paths = {getattr(route, "path", None) for route in ci_router.routes}
    assert not any(
        path and ("dependency" in path or "impact" in path or "extract" in path)
        for path in paths
        if isinstance(path, str)
    )
    # Phase 4 analysis route remains; Phase 5.3 stays DI-only.
    assert any(
        isinstance(path, str) and path.endswith("/analyses/code-change")
        for path in paths
    )

    providers = create_mock_providers()
    snapshot = get_repository_snapshot_provider(providers)
    service = get_dependency_extraction_service(snapshot)
    assert isinstance(service, DependencyExtractionService)
    assert hasattr(snapshot, "list_paths")
    assert hasattr(snapshot, "get_snapshot")
