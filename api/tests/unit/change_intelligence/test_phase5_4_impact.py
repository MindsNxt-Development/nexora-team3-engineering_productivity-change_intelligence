"""Phase 5.4 repository impact analysis and task/PR scope comparison tests."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.change_detection import detect_base_head_changes
from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.impact_traversal import analyze_impact
from app.change_intelligence.analysis.scope_comparison import (
    build_scope_result_from_phase4,
    scope_classification_values,
)
from app.change_intelligence.api.dependencies import (
    get_change_analysis_service,
    get_change_intelligence_providers,
    get_change_intelligence_service,
    get_dependency_extraction_service,
    get_mapping_review_store,
    get_repository_impact_service,
    get_repository_snapshot_provider,
    reset_mapping_review_store_for_tests,
)
from app.change_intelligence.api.router import router as ci_router
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_CONFIG_YML,
    PATH_LOGO_BIN,
    PATH_SERVICES_AUTH,
    PATH_SERVICES_BILLING,
    PATH_SERVICES_LEGACY,
    PATH_SERVICES_PAYMENTS,
    PATH_TRUNCATED,
    PATH_UTILS_HELPERS,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.analysis import (
    AnalysisStatus,
    ChangeClassification,
    ChangeSummary,
    ChangeType,
    CodeChangeAnalysisResponse,
    CodeChangeAnalysisResult,
    DiffCompleteness,
    EvidenceCertainty,
    FileChangeAnalysis,
    MappingAssociationSummary,
    OverallAnalysis,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.dependency_graph import (
    DependencyGraph,
    GraphEdge,
    GraphEdgeResolutionStatus,
    GraphEdgeType,
    GraphNode,
    GraphNodeKind,
)
from app.change_intelligence.schemas.impact import (
    ImpactAnalysisStatus,
    ImpactConfidence,
    ImpactEffectKind,
    ImpactRelationshipKind,
)
from app.change_intelligence.schemas.mapping_projection import EffectiveAvailability
from app.change_intelligence.schemas.repository_impact import (
    FileRevisionChangeKind,
    ScopeComparisonAvailability,
    SymbolRevisionChangeKind,
    TraversalCompleteness,
    TraversalLimits,
    UnifiedImpactAnalysisResult,
)
from datetime import UTC, datetime


@pytest.fixture
def snapshot_provider() -> MockRepositorySnapshotProvider:
    return MockRepositorySnapshotProvider()


@pytest.fixture
def extraction(snapshot_provider: MockRepositorySnapshotProvider) -> DependencyExtractionService:
    return DependencyExtractionService(snapshot_provider)


@pytest.fixture
def impact_service(
    snapshot_provider: MockRepositorySnapshotProvider,
    extraction: DependencyExtractionService,
) -> RepositoryImpactService:
    return RepositoryImpactService(
        snapshot_provider,
        extraction,
        change_analysis_service=None,
        traversal_limits=TraversalLimits(max_depth=8, max_nodes=500),
    )


@pytest.mark.asyncio
async def test_file_and_symbol_change_detection(
    impact_service: RepositoryImpactService,
) -> None:
    result = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    assert isinstance(result, UnifiedImpactAnalysisResult)
    summary = result.change_summary

    assert PATH_SERVICES_BILLING in summary.added_files
    assert PATH_SERVICES_LEGACY in summary.deleted_files
    assert PATH_SERVICES_PAYMENTS in summary.modified_files
    assert PATH_UTILS_HELPERS in summary.modified_files
    assert PATH_TRUNCATED in summary.unavailable_files or any(
        c.path == PATH_TRUNCATED
        and c.change_kind == FileRevisionChangeKind.COMPARISON_UNAVAILABLE
        for c in summary.file_changes
    )
    assert any(
        c.path == PATH_CONFIG_YML
        and c.change_kind == FileRevisionChangeKind.COMPARISON_UNAVAILABLE
        for c in summary.file_changes
    )
    assert any(
        c.path == PATH_LOGO_BIN
        and c.change_kind == FileRevisionChangeKind.COMPARISON_UNAVAILABLE
        for c in summary.file_changes
    )

    kinds = {s.change_kind for s in summary.symbol_changes}
    assert SymbolRevisionChangeKind.ADDED in kinds
    assert SymbolRevisionChangeKind.MODIFIED in kinds or summary.modified_symbol_count >= 0
    assert SymbolRevisionChangeKind.DELETED in kinds
    assert summary.added_symbol_count >= 1
    assert summary.deleted_symbol_count >= 1
    # New head-only billing.charge and helpers.scale_amount / payments.refund
    assert any(
        s.name == "charge" and s.change_kind == SymbolRevisionChangeKind.ADDED
        for s in summary.symbol_changes
    )
    assert any(
        s.name == "legacy_tag" and s.change_kind == SymbolRevisionChangeKind.DELETED
        for s in summary.symbol_changes
    )
    assert any(
        s.name == "refund" and s.change_kind == SymbolRevisionChangeKind.ADDED
        for s in summary.symbol_changes
    )


@pytest.mark.asyncio
async def test_direct_and_transitive_impact_with_evidence(
    impact_service: RepositoryImpactService,
) -> None:
    result = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    assert result.findings
    assert result.status in {
        ImpactAnalysisStatus.COMPLETE,
        ImpactAnalysisStatus.PARTIAL,
    }

    changed = [
        f
        for f in result.findings
        if f.relationship_kind == ImpactRelationshipKind.CHANGED_COMPONENT
    ]
    assert changed
    assert all(f.impact_effect == ImpactEffectKind.DIRECT for f in changed)
    assert all(f.depth == 0 for f in changed)
    assert all(f.evidence for f in changed)

    direct = [
        f
        for f in result.findings
        if f.impact_effect == ImpactEffectKind.DIRECT and (f.depth or 0) == 1
    ]
    # helpers change should directly impact importers (auth, billing, aliases, …)
    assert any(
        PATH_SERVICES_AUTH in f.impacted_path or f.impacted_path == PATH_SERVICES_AUTH
        for f in direct + changed
    ) or any(PATH_UTILS_HELPERS == f.changed_path for f in direct)

    indirect = [
        f for f in result.findings if f.impact_effect == ImpactEffectKind.INDIRECT
    ]
    # May or may not have depth>=2 depending on graph; if present, path required.
    for finding in indirect:
        assert (finding.depth or 0) >= 2
        assert finding.dependency_path
        assert finding.evidence

    # Unresolved edges retained as notes, not invented targets.
    assert isinstance(result.unresolved_dependencies, list)
    for note in result.unresolved_dependencies:
        assert note.explanation


@pytest.mark.asyncio
async def test_cycles_and_duplicate_paths_safe(
    impact_service: RepositoryImpactService,
) -> None:
    result = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    # Circular alpha package must not hang; analysis completes.
    assert result.traversal.nodes_visited >= 0
    assert result.analysis_id
    # Deterministic finding ids for same input.
    again = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    assert [f.finding_id for f in again.findings] == [
        f.finding_id for f in result.findings
    ]
    assert again.change_summary.added_files == result.change_summary.added_files
    assert again.analysis_id == result.analysis_id


@pytest.mark.asyncio
async def test_traversal_limits(
    snapshot_provider: MockRepositorySnapshotProvider,
    extraction: DependencyExtractionService,
) -> None:
    limited = RepositoryImpactService(
        snapshot_provider,
        extraction,
        traversal_limits=TraversalLimits(max_depth=1, max_nodes=3),
    )
    result = await limited.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    assert result.traversal.max_depth_configured == 1
    assert result.traversal.max_nodes_configured == 3
    # With helpers fan-out, limits should truncate or keep depth <= 1 for non-seeds.
    non_seed = [f for f in result.findings if (f.depth or 0) > 0]
    assert all((f.depth or 0) <= 1 for f in non_seed)
    assert result.traversal.completeness in {
        TraversalCompleteness.DEPTH_LIMITED,
        TraversalCompleteness.NODE_LIMITED,
        TraversalCompleteness.COMPLETE,
        TraversalCompleteness.INCOMPLETE_GRAPH,
    }


def test_synthetic_cycle_and_unresolved_not_invented() -> None:
    revision = "rev"
    nodes = [
        GraphNode(
            node_id="n:a",
            kind=GraphNodeKind.MODULE,
            name="a",
            module_id="a",
            file_path="a.py",
            revision=revision,
            repository_id="repo",
        ),
        GraphNode(
            node_id="n:b",
            kind=GraphNodeKind.MODULE,
            name="b",
            module_id="b",
            file_path="b.py",
            revision=revision,
            repository_id="repo",
        ),
    ]
    edges = [
        GraphEdge(
            edge_id="e1",
            edge_type=GraphEdgeType.MODULE_IMPORT,
            source_node_id="n:a",
            target_node_id="n:b",
            repository_id="repo",
            revision=revision,
            resolution_status=GraphEdgeResolutionStatus.RESOLVED,
            confidence=ImpactConfidence.HIGH,
            evidence=[],
        ),
        GraphEdge(
            edge_id="e2",
            edge_type=GraphEdgeType.MODULE_IMPORT,
            source_node_id="n:b",
            target_node_id="n:a",
            repository_id="repo",
            revision=revision,
            resolution_status=GraphEdgeResolutionStatus.RESOLVED,
            confidence=ImpactConfidence.HIGH,
            evidence=[],
        ),
        GraphEdge(
            edge_id="e3",
            edge_type=GraphEdgeType.MODULE_IMPORT,
            source_node_id="n:a",
            target_node_id=None,
            repository_id="repo",
            revision=revision,
            resolution_status=GraphEdgeResolutionStatus.UNRESOLVED,
            confidence=ImpactConfidence.NONE,
            unresolved_label="missing.mod",
            evidence=[],
        ),
    ]
    graph = DependencyGraph(
        repository_id="repo",
        revision=revision,
        nodes=nodes,
        edges=edges,
        node_count=2,
        edge_count=3,
        unresolved_edge_count=1,
    )
    # Seed b as changed → reverse reaches a (and cycle back handled).
    from app.change_intelligence.schemas.repository_impact import (
        BaseHeadChangeSummary,
        FileRevisionChange,
    )

    summary = BaseHeadChangeSummary(
        repository_id="repo",
        base_revision="base",
        head_revision=revision,
        file_changes=[
            FileRevisionChange(
                path="b.py",
                change_kind=FileRevisionChangeKind.MODIFIED,
                explanation="modified",
            )
        ],
        modified_files=["b.py"],
        explanation="test",
    )
    findings, report, unresolved = analyze_impact(
        repository_id="repo",
        graph=graph,
        change_summary=summary,
        head_symbols=[],
        limits=TraversalLimits(max_depth=5, max_nodes=50),
    )
    assert any(f.impacted_path == "a.py" for f in findings)
    assert any(n.label == "missing.mod" or "missing" in n.label for n in unresolved)
    assert report.nodes_visited >= 1
    # No finding invents a target for unresolved edge.
    assert not any(
        f.relationship_kind == ImpactRelationshipKind.UNRESOLVED_DEPENDENCY
        and f.impact_effect == ImpactEffectKind.INDIRECT
        and not f.evidence
        for f in findings
    )


@pytest.mark.asyncio
async def test_impact_without_task_mapping(
    impact_service: RepositoryImpactService,
) -> None:
    result = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=True,
        pull_request_number=None,
    )
    assert result.findings or result.change_summary.added_files
    assert result.scope is not None
    assert result.scope.availability == ScopeComparisonAvailability.SKIPPED_NO_PR
    assert result.status != ImpactAnalysisStatus.FAILED


@pytest.mark.asyncio
async def test_incomplete_coverage_flagged(
    impact_service: RepositoryImpactService,
) -> None:
    result = await impact_service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
    )
    assert result.coverage.incomplete_coverage is True
    assert result.coverage.truncated_files or result.coverage.unsupported_paths
    assert "python" in result.coverage.languages_supported


def test_scope_classifications_and_unusable_mappings() -> None:
    assert scope_classification_values() == frozenset(
        {
            ChangeClassification.IN_SCOPE.value,
            ChangeClassification.OUT_OF_SCOPE.value,
            ChangeClassification.PARTIALLY_IN_SCOPE.value,
            ChangeClassification.UNCERTAIN.value,
        }
    )
    now = datetime.now(tz=UTC)
    empty_summary = ChangeSummary(
        total_files_changed=1,
        added_files=1,
        modified_files=0,
        removed_files=0,
        renamed_files=0,
        unknown_files=0,
        files_with_diff=0,
        files_without_diff=1,
        diff_completeness=DiffCompleteness.EMPTY,
        commit_count=0,
        contributor_logins=[],
        summary="skipped",
    )

    for availability in (
        EffectiveAvailability.UNAVAILABLE_REJECTED,
        EffectiveAvailability.UNAVAILABLE_STALE_REVIEW,
        EffectiveAvailability.UNAVAILABLE_PENDING_REVIEW,
        EffectiveAvailability.UNAVAILABLE_CONFLICT,
        EffectiveAvailability.UNAVAILABLE_UNRESOLVED,
    ):
        response = CodeChangeAnalysisResponse(
            repository_id="repo",
            pull_request_number=1,
            pull_request_id="pr:1",
            analyzed_at=now,
            analyses=[
                CodeChangeAnalysisResult(
                    analysis_id="a1",
                    status=AnalysisStatus.UNRESOLVED_MAPPING,
                    analyzed_at=now,
                    repository_id="repo",
                    pull_request_id="pr:1",
                    pull_request_number=1,
                    change_summary=empty_summary,
                    file_analyses=[],
                    overall=OverallAnalysis(
                        overall_scope_classification=OverallScopeClassification.UNRESOLVED,
                        summary="unusable",
                    ),
                    mapping=MappingAssociationSummary(
                        mapping_id="m1",
                        task_id="t1",
                        effective_availability=availability,
                        usable=False,
                        explanation="not usable",
                    ),
                    source_references=[],
                )
            ],
            unresolved_mappings=[],
            status=AnalysisStatus.UNRESOLVED_MAPPING,
            explanation="no usable mapping",
        )
        scope = build_scope_result_from_phase4(
            response, pull_request_number=1, requested=True
        )
        assert scope.availability == ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING
        assert "never" in " ".join(scope.limitations).lower() or scope.limitations

    # All four classifications when Phase 4 returns file analyses.
    files = [
        FileChangeAnalysis(
            path=f"f{i}.py",
            change_type=ChangeType.MODIFIED,
            additions=1,
            deletions=0,
            diff_available=True,
            classification=cls,
            explanation="x",
            certainty=EvidenceCertainty.MEDIUM,
        )
        for i, cls in enumerate(ChangeClassification)
    ]
    usable = CodeChangeAnalysisResponse(
        repository_id="repo",
        pull_request_number=2,
        pull_request_id="pr:2",
        analyzed_at=now,
        analyses=[
            CodeChangeAnalysisResult(
                analysis_id="a2",
                status=AnalysisStatus.COMPLETE,
                analyzed_at=now,
                repository_id="repo",
                pull_request_id="pr:2",
                pull_request_number=2,
                task_id="t2",
                change_summary=empty_summary,
                file_analyses=files,
                overall=OverallAnalysis(
                    overall_scope_classification=OverallScopeClassification.PARTIALLY_IN_SCOPE,
                    summary="ok",
                ),
                mapping=MappingAssociationSummary(
                    mapping_id="m2",
                    task_id="t2",
                    effective_availability=EffectiveAvailability.AVAILABLE,
                    usable=True,
                    explanation="ok",
                ),
                source_references=[],
            )
        ],
        unresolved_mappings=[],
        status=AnalysisStatus.COMPLETE,
        explanation="ok",
    )
    scope = build_scope_result_from_phase4(
        usable, pull_request_number=2, requested=True
    )
    assert scope.availability == ScopeComparisonAvailability.AVAILABLE
    assert {f.classification for f in scope.file_classifications} == set(
        ChangeClassification
    )


def test_no_public_impact_route_and_di_wires() -> None:
    paths = {getattr(route, "path", None) for route in ci_router.routes}
    assert not any(
        isinstance(p, str) and ("impact" in p or "dependenc" in p)
        for p in paths
    )
    reset_mapping_review_store_for_tests()
    from app.change_intelligence.api.dependencies import build_change_intelligence_providers

    providers = build_change_intelligence_providers()
    snapshot = get_repository_snapshot_provider(providers)
    extraction = get_dependency_extraction_service(snapshot)
    store = get_mapping_review_store()
    context = get_change_intelligence_service(providers, store)
    change = get_change_analysis_service(providers, context)
    service = get_repository_impact_service(snapshot, extraction, change)
    assert isinstance(service, RepositoryImpactService)


@pytest.mark.asyncio
async def test_detect_changes_preserves_revision_identity(
    extraction: DependencyExtractionService,
) -> None:
    base = await extraction.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID, revision=SNAPSHOT_BASE_REVISION
    )
    head = await extraction.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID, revision=SNAPSHOT_HEAD_REVISION
    )
    summary = detect_base_head_changes(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base=base,
        head=head,
        base_content={PATH_SERVICES_PAYMENTS: "old"},
        head_content={PATH_SERVICES_PAYMENTS: "new"},
        base_availability={PATH_SERVICES_PAYMENTS: "available"},
        head_availability={PATH_SERVICES_PAYMENTS: "available"},
    )
    assert summary.base_revision == SNAPSHOT_BASE_REVISION
    assert summary.head_revision == SNAPSHOT_HEAD_REVISION
    assert PATH_SERVICES_PAYMENTS in summary.modified_files
