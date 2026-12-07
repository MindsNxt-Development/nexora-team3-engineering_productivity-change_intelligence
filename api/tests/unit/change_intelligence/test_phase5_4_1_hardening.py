"""Phase 5.4.1 validation & hardening regression tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.change_intelligence.analysis.change_detection import detect_base_head_changes
from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.impact_traversal import analyze_impact
from app.change_intelligence.analysis.scope_comparison import build_scope_result_from_phase4
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_SERVICES_AUTH,
    PATH_SERVICES_LEGACY,
    PATH_SERVICES_PAYMENTS,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.analysis import (
    AnalysisStatus,
    ChangeSummary,
    CodeChangeAnalysisResponse,
    CodeChangeAnalysisResult,
    DiffCompleteness,
    MappingAssociationSummary,
    OverallAnalysis,
    OverallScopeClassification,
)
from app.change_intelligence.schemas.dependency_extraction import (
    DependencyExtractionResult,
    ExtractionCoverage,
    ExtractionStatus,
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
    CodeSymbol,
    ImpactConfidence,
    ImpactEffectKind,
    ImpactRelationshipKind,
    SymbolKind,
)
from app.change_intelligence.schemas.mapping_projection import EffectiveAvailability
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    FileRevisionChange,
    FileRevisionChangeKind,
    ScopeComparisonAvailability,
    SymbolRevisionChange,
    SymbolRevisionChangeKind,
    TraversalCompleteness,
    TraversalLimits,
)


def _empty_extraction(revision: str, *, symbols=None, modules=None) -> DependencyExtractionResult:
    return DependencyExtractionResult(
        extraction_id=f"extract:{revision[:8]}",
        status=ExtractionStatus.COMPLETE,
        analyzed_at=datetime.now(tz=UTC),
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=revision,
        modules=modules or [],
        symbols=symbols or [],
        imports=[],
        explanation="test",
        coverage=ExtractionCoverage(
            repository_id=SNAPSHOT_REPOSITORY_ID,
            revision=revision,
            complete_repository_analysis=False,
        ),
    )


def _node(
    node_id: str,
    *,
    revision: str,
    kind: GraphNodeKind = GraphNodeKind.MODULE,
    name: str = "n",
    file_path: str | None = None,
    module_id: str | None = None,
    symbol_id: str | None = None,
) -> GraphNode:
    return GraphNode(
        node_id=node_id,
        kind=kind,
        name=name,
        qualname=module_id or name,
        module_id=module_id,
        file_path=file_path,
        symbol_id=symbol_id,
        revision=revision,
        repository_id="repo",
    )


def _edge(
    edge_id: str,
    *,
    revision: str,
    source: str,
    target: str | None,
    status: GraphEdgeResolutionStatus = GraphEdgeResolutionStatus.RESOLVED,
    unresolved_label: str | None = None,
    edge_type: GraphEdgeType = GraphEdgeType.MODULE_IMPORT,
) -> GraphEdge:
    return GraphEdge(
        edge_id=edge_id,
        edge_type=edge_type,
        source_node_id=source,
        target_node_id=target,
        repository_id="repo",
        revision=revision,
        resolution_status=status,
        confidence=(
            ImpactConfidence.HIGH
            if status == GraphEdgeResolutionStatus.RESOLVED
            else ImpactConfidence.NONE
        ),
        unresolved_label=unresolved_label,
        evidence=[],
    )


@pytest.fixture
def provider() -> MockRepositorySnapshotProvider:
    return MockRepositorySnapshotProvider()


@pytest.fixture
def service(provider: MockRepositorySnapshotProvider) -> RepositoryImpactService:
    extraction = DependencyExtractionService(provider)
    return RepositoryImpactService(
        provider,
        extraction,
        change_analysis_service=None,
        traversal_limits=TraversalLimits(max_depth=8, max_nodes=500),
    )


@pytest.mark.asyncio
async def test_deleted_module_base_dependents_and_head_unresolved(
    service: RepositoryImpactService,
) -> None:
    result = await service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
        include_extractions=True,
    )
    assert PATH_SERVICES_LEGACY in result.change_summary.deleted_files

    deleted_findings = [
        f
        for f in result.findings
        if f.changed_path == PATH_SERVICES_LEGACY
        or f.impacted_path == PATH_SERVICES_LEGACY
    ]
    assert deleted_findings

    # Base auth depended on legacy → mapped to head auth as direct impact.
    base_dep = [
        f
        for f in result.findings
        if f.changed_path == PATH_SERVICES_LEGACY
        and f.impacted_path == PATH_SERVICES_AUTH
        and f.impact_effect == ImpactEffectKind.DIRECT
        and f.depth == 1
    ]
    assert base_dep
    assert any("base" in (e.method or "") for f in base_dep for e in f.evidence)

    # Head payments still references deleted legacy via unresolved import.
    unresolved_hit = [
        f
        for f in result.findings
        if f.relationship_kind == ImpactRelationshipKind.UNRESOLVED_DEPENDENCY
        and f.impacted_path == PATH_SERVICES_PAYMENTS
    ]
    assert unresolved_hit
    assert all(f.limitations for f in unresolved_hit)

    # Coverage must mention unresolved notes (not silent).
    assert any(
        "Non-resolved dependency notes" in line for line in result.coverage.limitations
    )


def test_deleted_symbol_and_rename_detection() -> None:
    base_rev = "base"
    head_rev = "head"
    body = "def shared():\n    return 1\n"
    base = _empty_extraction(
        base_rev,
        symbols=[
            CodeSymbol(
                symbol_id=f"sym:{base_rev}:pkg.mod:gone",
                file_path="pkg/mod.py",
                name="gone",
                qualname="gone",
                kind=SymbolKind.FUNCTION,
                revision=base_rev,
                module_id="pkg.mod",
                start_line=1,
                end_line=2,
            ),
            CodeSymbol(
                symbol_id=f"sym:{base_rev}:old.path:shared",
                file_path="old/path.py",
                name="shared",
                qualname="shared",
                kind=SymbolKind.FUNCTION,
                revision=base_rev,
                module_id="old.path",
                start_line=1,
                end_line=2,
            ),
        ],
    )
    head = _empty_extraction(
        head_rev,
        symbols=[
            CodeSymbol(
                symbol_id=f"sym:{head_rev}:pkg.mod:kept",
                file_path="pkg/mod.py",
                name="kept",
                qualname="kept",
                kind=SymbolKind.FUNCTION,
                revision=head_rev,
                module_id="pkg.mod",
                start_line=1,
                end_line=2,
            ),
            CodeSymbol(
                symbol_id=f"sym:{head_rev}:new.path:shared",
                file_path="new/path.py",
                name="shared",
                qualname="shared",
                kind=SymbolKind.FUNCTION,
                revision=head_rev,
                module_id="new.path",
                start_line=1,
                end_line=2,
            ),
        ],
    )
    summary = detect_base_head_changes(
        repository_id="repo",
        base=base,
        head=head,
        base_content={
            "pkg/mod.py": "def gone():\n    return 0\n",
            "old/path.py": body,
        },
        head_content={
            "pkg/mod.py": "def kept():\n    return 1\n",
            "new/path.py": body,
        },
        base_availability={
            "pkg/mod.py": "available",
            "old/path.py": "available",
        },
        head_availability={
            "pkg/mod.py": "available",
            "new/path.py": "available",
        },
    )
    assert "old/path.py" in summary.deleted_files
    assert "new/path.py" in summary.added_files
    deleted = next(c for c in summary.file_changes if c.path == "old/path.py")
    added = next(c for c in summary.file_changes if c.path == "new/path.py")
    assert deleted.possible_rename_peer == "new/path.py"
    assert added.possible_rename_peer == "old/path.py"
    assert any(s.name == "gone" and s.change_kind == SymbolRevisionChangeKind.DELETED for s in summary.symbol_changes)


def test_deleted_module_without_inventing_when_no_evidence() -> None:
    head = DependencyGraph(
        repository_id="repo",
        revision="head",
        nodes=[
            _node("n:a", revision="head", name="a", file_path="a.py", module_id="a"),
        ],
        edges=[],
        node_count=1,
        edge_count=0,
    )
    summary = BaseHeadChangeSummary(
        repository_id="repo",
        base_revision="base",
        head_revision="head",
        file_changes=[
            FileRevisionChange(
                path="gone.py",
                change_kind=FileRevisionChangeKind.DELETED,
                explanation="deleted",
            )
        ],
        deleted_files=["gone.py"],
        explanation="test",
    )
    findings, report, _ = analyze_impact(
        repository_id="repo",
        graph=head,
        change_summary=summary,
        head_symbols=[],
        base_graph=None,
        limits=TraversalLimits(max_depth=4, max_nodes=50),
    )
    # Depth-0 deleted finding only — no invented dependents.
    assert any(
        f.impacted_path == "gone.py"
        and f.relationship_kind == ImpactRelationshipKind.CHANGED_COMPONENT
        for f in findings
    )
    assert not any(
        f.depth == 1 and f.relationship_kind == ImpactRelationshipKind.CONFIRMED_IMPORT
        for f in findings
    )
    assert any("Base dependency graph unavailable" in line for line in report.limitations)


def test_reverse_traversal_cycles_duplicates_disconnected_multi_seed() -> None:
    rev = "head"
    # a ↔ b cycle; c → a; d disconnected; seeds b and a.
    nodes = [
        _node("n:a", revision=rev, name="a", file_path="a.py", module_id="a"),
        _node("n:b", revision=rev, name="b", file_path="b.py", module_id="b"),
        _node("n:c", revision=rev, name="c", file_path="c.py", module_id="c"),
        _node("n:d", revision=rev, name="d", file_path="d.py", module_id="d"),
    ]
    edges = [
        _edge("e_ab", revision=rev, source="n:a", target="n:b"),
        _edge("e_ba", revision=rev, source="n:b", target="n:a"),
        _edge("e_ca", revision=rev, source="n:c", target="n:a"),
        # unresolved external — must not invent impact
        _edge(
            "e_ext",
            revision=rev,
            source="n:c",
            target=None,
            status=GraphEdgeResolutionStatus.UNRESOLVED,
            unresolved_label="external:requests",
        ),
        _edge(
            "e_amb",
            revision=rev,
            source="n:c",
            target=None,
            status=GraphEdgeResolutionStatus.AMBIGUOUS,
            unresolved_label="pkg.util",
        ),
    ]
    graph = DependencyGraph(
        repository_id="repo",
        revision=rev,
        nodes=nodes,
        edges=edges,
        node_count=4,
        edge_count=5,
        unresolved_edge_count=2,
    )
    summary = BaseHeadChangeSummary(
        repository_id="repo",
        base_revision="base",
        head_revision=rev,
        file_changes=[
            FileRevisionChange(
                path="a.py",
                change_kind=FileRevisionChangeKind.MODIFIED,
                explanation="mod a",
            ),
            FileRevisionChange(
                path="b.py",
                change_kind=FileRevisionChangeKind.MODIFIED,
                explanation="mod b",
            ),
        ],
        modified_files=["a.py", "b.py"],
        symbol_changes=[
            SymbolRevisionChange(
                stable_key="a|f|function",
                change_kind=SymbolRevisionChangeKind.MODIFIED,
                file_path="a.py",
                name="f",
                kind="function",
                explanation="sym",
            )
        ],
        explanation="multi",
    )
    findings1, report1, notes = analyze_impact(
        repository_id="repo",
        graph=graph,
        change_summary=summary,
        head_symbols=[],
        limits=TraversalLimits(max_depth=5, max_nodes=100),
    )
    findings2, report2, _ = analyze_impact(
        repository_id="repo",
        graph=graph,
        change_summary=summary,
        head_symbols=[],
        limits=TraversalLimits(max_depth=5, max_nodes=100),
    )
    assert [f.finding_id for f in findings1] == [f.finding_id for f in findings2]
    assert report1.nodes_visited == report2.nodes_visited
    assert any(f.impacted_path == "c.py" for f in findings1)
    assert not any(f.impacted_path == "d.py" for f in findings1)  # disconnected
    # External unresolved retained in notes, not as resolved impact.
    assert any((n.label or "").startswith("external:") for n in notes)
    assert not any(
        f.relationship_kind == ImpactRelationshipKind.CONFIRMED_IMPORT
        and "requests" in f.explanation
        for f in findings1
    )
    # Ambiguous covered in classification limitations.
    assert any("ambiguous" in line for line in report1.limitations) or any(
        n.resolution_status == "ambiguous" for n in notes
    )


def test_traversal_limits_and_large_synthetic_graph_deterministic() -> None:
    rev = "head"
    # Chain seed ← n1 ← n2 ← ... ← n40
    nodes = [
        _node("n:seed", revision=rev, name="seed", file_path="seed.py", module_id="seed")
    ]
    edges: list[GraphEdge] = []
    prev = "n:seed"
    for i in range(1, 41):
        nid = f"n:{i}"
        nodes.append(
            _node(
                nid,
                revision=rev,
                name=str(i),
                file_path=f"f{i}.py",
                module_id=f"m{i}",
            )
        )
        edges.append(
            _edge(f"e{i}", revision=rev, source=nid, target=prev)
        )
        prev = nid
    # Shuffle edge insertion order — still deterministic after sort.
    edges = list(reversed(edges))
    graph = DependencyGraph(
        repository_id="repo",
        revision=rev,
        nodes=nodes,
        edges=edges,
        node_count=len(nodes),
        edge_count=len(edges),
    )
    summary = BaseHeadChangeSummary(
        repository_id="repo",
        base_revision="base",
        head_revision=rev,
        file_changes=[
            FileRevisionChange(
                path="seed.py",
                change_kind=FileRevisionChangeKind.MODIFIED,
                explanation="seed",
            )
        ],
        modified_files=["seed.py"],
        explanation="chain",
    )
    limited = TraversalLimits(max_depth=3, max_nodes=10)
    f1, r1, _ = analyze_impact(
        repository_id="repo",
        graph=graph,
        change_summary=summary,
        head_symbols=[],
        limits=limited,
    )
    f2, r2, _ = analyze_impact(
        repository_id="repo",
        graph=graph,
        change_summary=summary,
        head_symbols=[],
        limits=limited,
    )
    assert [x.finding_id for x in f1] == [x.finding_id for x in f2]
    assert r1.completeness in {
        TraversalCompleteness.DEPTH_LIMITED,
        TraversalCompleteness.NODE_LIMITED,
    }
    assert r1.truncated is True
    assert r1.nodes_visited <= limited.max_nodes
    assert all((f.depth or 0) <= limited.max_depth for f in f1 if (f.depth or 0) > 0)


def test_scope_independent_of_impact_and_mapping_states() -> None:
    now = datetime.now(tz=UTC)
    empty = ChangeSummary(
        total_files_changed=0,
        added_files=0,
        modified_files=0,
        removed_files=0,
        renamed_files=0,
        unknown_files=0,
        files_with_diff=0,
        files_without_diff=0,
        diff_completeness=DiffCompleteness.EMPTY,
        commit_count=0,
        contributor_logins=[],
        summary="x",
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
            pull_request_number=9,
            pull_request_id="pr:9",
            analyzed_at=now,
            analyses=[
                CodeChangeAnalysisResult(
                    analysis_id="a",
                    status=AnalysisStatus.UNRESOLVED_MAPPING,
                    analyzed_at=now,
                    repository_id="repo",
                    pull_request_id="pr:9",
                    pull_request_number=9,
                    change_summary=empty,
                    overall=OverallAnalysis(
                        overall_scope_classification=OverallScopeClassification.UNRESOLVED,
                        summary="no",
                    ),
                    mapping=MappingAssociationSummary(
                        mapping_id="m",
                        task_id="t",
                        effective_availability=availability,
                        usable=False,
                        explanation="no",
                    ),
                    source_references=[],
                )
            ],
            unresolved_mappings=[],
            status=AnalysisStatus.UNRESOLVED_MAPPING,
            explanation="unusable",
        )
        scope = build_scope_result_from_phase4(
            response, pull_request_number=9, requested=True
        )
        assert scope.availability == ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING
        assert not scope.file_classifications


@pytest.mark.asyncio
async def test_impact_without_mapping_still_works(
    service: RepositoryImpactService,
) -> None:
    result = await service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=True,
        pull_request_number=None,
    )
    assert result.findings
    assert result.scope is not None
    assert result.scope.availability == ScopeComparisonAvailability.SKIPPED_NO_PR
    # Impact findings exist independently of scope skip.
    assert any(
        f.relationship_kind == ImpactRelationshipKind.CHANGED_COMPONENT
        for f in result.findings
    )


@pytest.mark.asyncio
async def test_base_head_graphs_not_mixed(
    service: RepositoryImpactService,
) -> None:
    result = await service.analyze(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        base_revision=SNAPSHOT_BASE_REVISION,
        head_revision=SNAPSHOT_HEAD_REVISION,
        include_scope=False,
        include_extractions=True,
    )
    assert result.head_dependency_graph is not None
    assert result.head_dependency_graph.revision == SNAPSHOT_HEAD_REVISION
    assert result.base_extraction is not None
    assert result.base_extraction.dependency_graph is not None
    assert (
        result.base_extraction.dependency_graph.revision == SNAPSHOT_BASE_REVISION
    )
    # No finding evidence should claim a base node_id as a head revision id.
    for finding in result.findings:
        for hop in finding.dependency_path:
            if hop.from_node_id.startswith("node:module:"):
                assert SNAPSHOT_BASE_REVISION not in hop.from_node_id or (
                    finding.limitations
                    and any("base" in lim.lower() for lim in finding.limitations)
                )
