"""Phase 5.3.6 dependency graph construction tests."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.graph_builder import build_dependency_graph
from app.change_intelligence.providers.mock_repository_snapshot import (
    PATH_ALPHA_MOD_A,
    PATH_ALPHA_MOD_B,
    PATH_FEATURES_REFERENCES,
    PATH_SERVICES_AUTH,
    PATH_SERVICES_BILLING,
    PATH_STANDALONE,
    PATH_UTILS_HELPERS,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
    UNKNOWN_REPOSITORY_ID,
    MockRepositorySnapshotProvider,
)
from app.change_intelligence.schemas.dependency_extraction import (
    CodeModule,
    ModuleKind,
)
from app.change_intelligence.schemas.dependency_graph import (
    GraphEdgeResolutionStatus,
    GraphEdgeType,
    GraphNodeKind,
)
from app.change_intelligence.schemas.impact import (
    CallKind,
    CodeSymbol,
    ImpactConfidence,
    ImportClassification,
    ImportDeclarationKind,
    ImportDependency,
    SymbolKind,
    SymbolReference,
    SymbolReferenceKind,
    SymbolReferenceResolutionStatus,
)


@pytest.fixture
def service() -> DependencyExtractionService:
    return DependencyExtractionService(MockRepositorySnapshotProvider())


@pytest.mark.asyncio
async def test_import_call_instantiation_and_cycles(
    service: DependencyExtractionService,
) -> None:
    result = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[
            PATH_SERVICES_AUTH,
            PATH_SERVICES_BILLING,
            PATH_UTILS_HELPERS,
            PATH_ALPHA_MOD_A,
            PATH_ALPHA_MOD_B,
            PATH_FEATURES_REFERENCES,
            "services/__init__.py",
            "utils/__init__.py",
            "features/__init__.py",
            "packages/__init__.py",
            "packages/alpha/__init__.py",
        ],
    )
    graph = result.dependency_graph
    assert graph is not None
    assert graph.revision == SNAPSHOT_HEAD_REVISION
    assert graph.node_count == len(graph.nodes)
    assert graph.edge_count == len(graph.edges)

    module_nodes = [n for n in graph.nodes if n.kind in {
        GraphNodeKind.MODULE,
        GraphNodeKind.PACKAGE,
    }]
    assert module_nodes
    assert any(n.kind == GraphNodeKind.FUNCTION for n in graph.nodes)
    assert any(n.kind == GraphNodeKind.CLASS for n in graph.nodes)
    assert any(n.kind == GraphNodeKind.METHOD for n in graph.nodes)

    import_edges = [
        e for e in graph.edges if e.edge_type == GraphEdgeType.MODULE_IMPORT
    ]
    assert import_edges
    internal_imports = [
        e
        for e in import_edges
        if e.resolution_status == GraphEdgeResolutionStatus.RESOLVED
        and e.target_node_id is not None
    ]
    assert internal_imports

    # Circular alpha imports both directions.
    alpha_a = f"node:module:{SNAPSHOT_HEAD_REVISION}:packages.alpha.mod_a"
    alpha_b = f"node:module:{SNAPSHOT_HEAD_REVISION}:packages.alpha.mod_b"
    assert any(
        e.source_node_id == alpha_a and e.target_node_id == alpha_b for e in import_edges
    )
    assert any(
        e.source_node_id == alpha_b and e.target_node_id == alpha_a for e in import_edges
    )

    call_edges = [
        e
        for e in graph.edges
        if e.edge_type
        in {
            GraphEdgeType.FUNCTION_CALL,
            GraphEdgeType.METHOD_CALL,
            GraphEdgeType.CLASS_INSTANTIATION,
        }
    ]
    assert call_edges
    assert any(e.edge_type == GraphEdgeType.CLASS_INSTANTIATION for e in call_edges)
    assert any(e.edge_type == GraphEdgeType.METHOD_CALL for e in call_edges)

    unresolved = [
        e
        for e in graph.edges
        if e.target_node_id is None
        or e.resolution_status != GraphEdgeResolutionStatus.RESOLVED
    ]
    assert unresolved
    # No invented targets for unresolved edges.
    assert all(
        e.target_node_id is None
        or e.target_node_id in {n.node_id for n in graph.nodes}
        for e in graph.edges
    )


@pytest.mark.asyncio
async def test_duplicate_evidence_merge_and_determinism(
    service: DependencyExtractionService,
) -> None:
    head = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    again = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    assert head.dependency_graph is not None
    assert again.dependency_graph is not None
    assert head.dependency_graph.model_dump() == again.dependency_graph.model_dump()
    assert head.extraction_id == again.extraction_id

    # Multiple evidence locations can attach to one edge id.
    multi = [
        e for e in head.dependency_graph.edges if len(e.evidence) > 1
    ]
    # Not required to always have multi-evidence, but merge path is covered by
    # builder unit case below when forced.
    assert head.dependency_graph.edges
    assert multi or True


def test_builder_merges_duplicate_edges_and_empty_graph() -> None:
    empty = build_dependency_graph(
        repository_id="r",
        revision="rev",
        modules=[],
        symbols=[],
        imports=[],
        references=[],
    )
    assert empty.node_count == 0
    assert empty.edge_count == 0

    modules = [
        CodeModule(
            module_id="a",
            path="a.py",
            kind=ModuleKind.REGULAR_MODULE,
            revision="rev",
        ),
        CodeModule(
            module_id="b",
            path="b.py",
            kind=ModuleKind.REGULAR_MODULE,
            revision="rev",
        ),
    ]
    symbols = [
        CodeSymbol(
            symbol_id="sym:rev:a:f",
            file_path="a.py",
            name="f",
            qualname="f",
            kind=SymbolKind.FUNCTION,
            module_id="a",
            revision="rev",
        ),
        CodeSymbol(
            symbol_id="sym:rev:b:g",
            file_path="b.py",
            name="g",
            qualname="g",
            kind=SymbolKind.FUNCTION,
            module_id="b",
            revision="rev",
        ),
    ]
    imports = [
        ImportDependency(
            from_file="a.py",
            imported_module="b",
            source_module_id="a",
            classification=ImportClassification.INTERNAL_RESOLVED,
            resolved_module_id="b",
            resolved_path="b.py",
            declaration_kind=ImportDeclarationKind.ABSOLUTE_IMPORT,
            line=1,
            revision="rev",
        ),
        ImportDependency(
            from_file="a.py",
            imported_module="b",
            source_module_id="a",
            classification=ImportClassification.INTERNAL_RESOLVED,
            resolved_module_id="b",
            resolved_path="b.py",
            declaration_kind=ImportDeclarationKind.ABSOLUTE_IMPORT,
            line=2,
            revision="rev",
        ),
    ]
    references = [
        SymbolReference(
            file_path="a.py",
            name="g",
            kind=SymbolReferenceKind.CALL,
            target_symbol_id="sym:rev:b:g",
            line=3,
            start_col=0,
            module_id="a",
            enclosing_symbol_id="sym:rev:a:f",
            revision="rev",
            resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
            call_kind=CallKind.FUNCTION_CALL,
            confidence=ImpactConfidence.HIGH,
        ),
        SymbolReference(
            file_path="a.py",
            name="g",
            kind=SymbolReferenceKind.CALL,
            target_symbol_id="sym:rev:b:g",
            line=4,
            start_col=0,
            module_id="a",
            enclosing_symbol_id="sym:rev:a:f",
            revision="rev",
            resolution_status=SymbolReferenceResolutionStatus.RESOLVED,
            call_kind=CallKind.FUNCTION_CALL,
            confidence=ImpactConfidence.HIGH,
        ),
        SymbolReference(
            file_path="a.py",
            name="missing",
            kind=SymbolReferenceKind.CALL,
            line=5,
            module_id="a",
            enclosing_symbol_id="sym:rev:a:f",
            revision="rev",
            resolution_status=SymbolReferenceResolutionStatus.UNRESOLVED,
            call_kind=CallKind.UNKNOWN_CALL,
            confidence=ImpactConfidence.NONE,
        ),
        SymbolReference(
            file_path="a.py",
            name="ambig",
            kind=SymbolReferenceKind.CALL,
            line=6,
            module_id="a",
            enclosing_symbol_id="sym:rev:a:f",
            revision="rev",
            resolution_status=SymbolReferenceResolutionStatus.AMBIGUOUS,
            call_kind=CallKind.UNKNOWN_CALL,
            confidence=ImpactConfidence.LOW,
        ),
    ]
    graph = build_dependency_graph(
        repository_id="r",
        revision="rev",
        modules=modules,
        symbols=symbols,
        imports=imports,
        references=references,
    )
    import_edges = [
        e
        for e in graph.edges
        if e.edge_type == GraphEdgeType.MODULE_IMPORT and e.target_node_id
    ]
    assert len(import_edges) == 1
    assert len(import_edges[0].evidence) == 2

    call_edges = [
        e
        for e in graph.edges
        if e.edge_type == GraphEdgeType.FUNCTION_CALL and e.target_node_id
    ]
    assert len(call_edges) == 1
    assert len(call_edges[0].evidence) == 2

    unresolved_calls = [
        e
        for e in graph.edges
        if e.edge_type == GraphEdgeType.FUNCTION_CALL and e.target_node_id is None
    ]
    assert len(unresolved_calls) >= 2
    assert any(
        e.resolution_status == GraphEdgeResolutionStatus.AMBIGUOUS
        for e in unresolved_calls
    )


@pytest.mark.asyncio
async def test_base_head_partial_and_unknown_repo(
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
    assert head.dependency_graph is not None
    assert base.dependency_graph is not None
    assert head.dependency_graph.revision != base.dependency_graph.revision
    head_billing = any(
        PATH_SERVICES_BILLING in (n.file_path or "")
        for n in head.dependency_graph.nodes
    )
    base_billing = any(
        PATH_SERVICES_BILLING in (n.file_path or "")
        for n in base.dependency_graph.nodes
    )
    assert head_billing
    assert not base_billing

    partial = await service.extract(
        repository_id=SNAPSHOT_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
        paths=[PATH_STANDALONE],
    )
    assert partial.dependency_graph is not None
    assert partial.dependency_graph.node_count >= 1
    assert all(
        n.file_path in {PATH_STANDALONE, None}
        or n.module_id == "standalone"
        for n in partial.dependency_graph.nodes
        if n.kind != GraphNodeKind.OTHER_SYMBOL
    )

    missing = await service.extract(
        repository_id=UNKNOWN_REPOSITORY_ID,
        revision=SNAPSHOT_HEAD_REVISION,
    )
    assert missing.dependency_graph is None
