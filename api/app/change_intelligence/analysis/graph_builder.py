"""Deterministic dependency graph construction (Phase 5.3.6).

Builds nodes/edges from modules, symbols, resolved imports, and references.
Does not traverse the graph or compute impact.
"""

from __future__ import annotations

from hashlib import sha1

from app.change_intelligence.schemas.dependency_extraction import CodeModule, ModuleKind
from app.change_intelligence.schemas.dependency_graph import (
    DependencyGraph,
    GraphEdge,
    GraphEdgeEvidence,
    GraphEdgeResolutionStatus,
    GraphEdgeType,
    GraphNode,
    GraphNodeKind,
    UnresolvedGraphObservation,
)
from app.change_intelligence.schemas.impact import (
    CallKind,
    CodeSymbol,
    ImpactConfidence,
    ImportClassification,
    ImportDependency,
    SymbolKind,
    SymbolReference,
    SymbolReferenceKind,
    SymbolReferenceResolutionStatus,
)


def _module_node_id(revision: str, module_id: str) -> str:
    return f"node:module:{revision}:{module_id}"


def _symbol_node_id(symbol_id: str) -> str:
    return f"node:symbol:{symbol_id}"


def _edge_id(
    *,
    edge_type: GraphEdgeType,
    source_node_id: str,
    target_node_id: str | None,
    unresolved_label: str | None,
) -> str:
    raw = (
        f"{edge_type.value}|{source_node_id}|{target_node_id or ''}|"
        f"{unresolved_label or ''}"
    )
    digest = sha1(raw.encode()).hexdigest()[:20]
    return f"edge:{digest}"


def _observation_id(*, kind: str, file_path: str, label: str, line: int | None) -> str:
    raw = f"{kind}|{file_path}|{label}|{line or 0}"
    return f"obs:{sha1(raw.encode()).hexdigest()[:16]}"


def _symbol_node_kind(symbol: CodeSymbol) -> GraphNodeKind:
    if symbol.kind in {SymbolKind.CLASS, SymbolKind.NESTED_CLASS}:
        return GraphNodeKind.CLASS
    if symbol.kind in {
        SymbolKind.METHOD,
        SymbolKind.STATIC_METHOD,
        SymbolKind.CLASS_METHOD,
    }:
        return GraphNodeKind.METHOD
    if symbol.kind in {
        SymbolKind.FUNCTION,
        SymbolKind.ASYNC_FUNCTION,
        SymbolKind.NESTED_FUNCTION,
    }:
        return GraphNodeKind.FUNCTION
    return GraphNodeKind.OTHER_SYMBOL


def _module_node_kind(module: CodeModule) -> GraphNodeKind:
    if module.kind == ModuleKind.PACKAGE or module.is_package_init:
        return GraphNodeKind.PACKAGE
    return GraphNodeKind.MODULE


def _confidence_from_reference(
    reference: SymbolReference,
) -> ImpactConfidence:
    if reference.confidence is not None:
        return reference.confidence
    if reference.resolution_status == SymbolReferenceResolutionStatus.RESOLVED:
        return ImpactConfidence.HIGH
    if reference.resolution_status == SymbolReferenceResolutionStatus.AMBIGUOUS:
        return ImpactConfidence.LOW
    if (
        reference.resolution_status
        == SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC
    ):
        return ImpactConfidence.NONE
    return ImpactConfidence.NONE


def _edge_type_for_call(call_kind: CallKind | None) -> GraphEdgeType:
    if call_kind == CallKind.METHOD_CALL:
        return GraphEdgeType.METHOD_CALL
    if call_kind == CallKind.CONSTRUCTOR_CALL:
        return GraphEdgeType.CLASS_INSTANTIATION
    return GraphEdgeType.FUNCTION_CALL


def _resolution_status_for_reference(
    reference: SymbolReference,
) -> GraphEdgeResolutionStatus:
    if reference.resolution_status == SymbolReferenceResolutionStatus.RESOLVED:
        return GraphEdgeResolutionStatus.RESOLVED
    if reference.resolution_status == SymbolReferenceResolutionStatus.AMBIGUOUS:
        return GraphEdgeResolutionStatus.AMBIGUOUS
    if (
        reference.resolution_status
        == SymbolReferenceResolutionStatus.UNSUPPORTED_DYNAMIC
    ):
        return GraphEdgeResolutionStatus.UNSUPPORTED
    return GraphEdgeResolutionStatus.UNRESOLVED


def build_dependency_graph(
    *,
    repository_id: str,
    revision: str,
    modules: list[CodeModule],
    symbols: list[CodeSymbol],
    imports: list[ImportDependency],
    references: list[SymbolReference],
) -> DependencyGraph:
    nodes_by_id: dict[str, GraphNode] = {}
    edges_by_id: dict[str, GraphEdge] = {}
    observations_by_id: dict[str, UnresolvedGraphObservation] = {}
    limitations: list[str] = [
        "Dependency graph is structural only; traversal and impact are not computed",
        "Unresolved/ambiguous relationships do not invent target nodes",
        "Cycles are retained as ordinary directed edges",
    ]

    def add_node(node: GraphNode) -> None:
        existing = nodes_by_id.get(node.node_id)
        if existing is None:
            nodes_by_id[node.node_id] = node
            return
        # Prefer richer metadata if a later insert has more fields.
        nodes_by_id[node.node_id] = existing.model_copy(
            update={
                "qualname": existing.qualname or node.qualname,
                "file_path": existing.file_path or node.file_path,
                "symbol_id": existing.symbol_id or node.symbol_id,
                "module_id": existing.module_id or node.module_id,
            }
        )

    def add_edge(edge: GraphEdge) -> None:
        existing = edges_by_id.get(edge.edge_id)
        if existing is None:
            edges_by_id[edge.edge_id] = edge
            return
        merged_evidence = sorted(
            [*existing.evidence, *edge.evidence],
            key=lambda item: (
                item.source_file_path,
                item.start_line or 0,
                item.start_col or 0,
                item.expression or "",
            ),
        )
        # Deduplicate identical evidence rows.
        unique: list[GraphEdgeEvidence] = []
        seen: set[tuple] = set()
        for item in merged_evidence:
            key = (
                item.source_file_path,
                item.start_line,
                item.start_col,
                item.end_line,
                item.end_col,
                item.expression,
                item.explanation,
            )
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        # Keep the stronger confidence if mixed.
        confidence = existing.confidence
        order = {
            ImpactConfidence.HIGH: 3,
            ImpactConfidence.MEDIUM: 2,
            ImpactConfidence.LOW: 1,
            ImpactConfidence.NONE: 0,
        }
        if order.get(edge.confidence, 0) > order.get(existing.confidence, 0):
            confidence = edge.confidence
        edges_by_id[edge.edge_id] = existing.model_copy(
            update={"evidence": unique, "confidence": confidence}
        )

    def add_observation(observation: UnresolvedGraphObservation) -> None:
        existing = observations_by_id.get(observation.observation_id)
        if existing is None:
            observations_by_id[observation.observation_id] = observation
            return
        merged = sorted(
            [*existing.evidence, *observation.evidence],
            key=lambda item: (
                item.source_file_path,
                item.start_line or 0,
                item.start_col or 0,
            ),
        )
        observations_by_id[observation.observation_id] = existing.model_copy(
            update={"evidence": merged}
        )

    # Nodes from modules / packages.
    for module in modules:
        if module.kind in {ModuleKind.UNSUPPORTED}:
            continue
        add_node(
            GraphNode(
                node_id=_module_node_id(revision, module.module_id),
                kind=_module_node_kind(module),
                name=module.module_id.split(".")[-1] or module.module_id,
                qualname=module.module_id,
                module_id=module.module_id,
                file_path=module.path,
                revision=revision,
                repository_id=repository_id,
            )
        )

    # Nodes from symbols.
    for symbol in symbols:
        add_node(
            GraphNode(
                node_id=_symbol_node_id(symbol.symbol_id),
                kind=_symbol_node_kind(symbol),
                name=symbol.name,
                qualname=symbol.qualname,
                module_id=symbol.module_id,
                file_path=symbol.file_path,
                symbol_id=symbol.symbol_id,
                revision=revision,
                repository_id=repository_id,
            )
        )

    # Module import edges (internal only create targets that already exist).
    for item in imports:
        source_module_id = item.source_module_id
        if not source_module_id:
            continue
        source_id = _module_node_id(revision, source_module_id)
        if source_id not in nodes_by_id:
            # Ensure source module node exists when index omitted scripts etc.
            add_node(
                GraphNode(
                    node_id=source_id,
                    kind=GraphNodeKind.MODULE,
                    name=source_module_id.split(".")[-1],
                    qualname=source_module_id,
                    module_id=source_module_id,
                    file_path=item.from_file,
                    revision=revision,
                    repository_id=repository_id,
                )
            )

        evidence = GraphEdgeEvidence(
            source_file_path=item.from_file,
            start_line=item.line,
            start_col=item.column,
            end_line=item.end_line,
            end_col=item.end_column,
            expression=item.statement_text or item.imported_module,
            explanation=item.resolution_explanation,
            method="import_resolution",
        )

        if (
            item.classification == ImportClassification.INTERNAL_RESOLVED
            and item.resolved_module_id
        ):
            target_id = _module_node_id(revision, item.resolved_module_id)
            if target_id not in nodes_by_id:
                # Do not invent nodes outside the module index; record observation.
                add_observation(
                    UnresolvedGraphObservation(
                        observation_id=_observation_id(
                            kind="missing_import_target",
                            file_path=item.from_file,
                            label=item.resolved_module_id,
                            line=item.line,
                        ),
                        kind="missing_import_target",
                        repository_id=repository_id,
                        revision=revision,
                        source_file_path=item.from_file,
                        label=item.resolved_module_id,
                        explanation=(
                            "Internal import resolved to a module id not present "
                            "as a graph node"
                        ),
                        evidence=[evidence],
                    )
                )
                continue
            edge = GraphEdge(
                edge_id=_edge_id(
                    edge_type=GraphEdgeType.MODULE_IMPORT,
                    source_node_id=source_id,
                    target_node_id=target_id,
                    unresolved_label=None,
                ),
                edge_type=GraphEdgeType.MODULE_IMPORT,
                source_node_id=source_id,
                target_node_id=target_id,
                repository_id=repository_id,
                revision=revision,
                resolution_status=GraphEdgeResolutionStatus.RESOLVED,
                confidence=ImpactConfidence.HIGH,
                evidence=[evidence],
            )
            add_edge(edge)
            continue

        # Non-internal imports — explicit edges without inventing target nodes.
        label = item.absolute_module_name or item.imported_module
        if item.classification == ImportClassification.AMBIGUOUS:
            status = GraphEdgeResolutionStatus.AMBIGUOUS
            confidence = ImpactConfidence.LOW
        elif item.classification == ImportClassification.STDLIB:
            status = GraphEdgeResolutionStatus.UNRESOLVED
            confidence = ImpactConfidence.MEDIUM
            label = f"stdlib:{label}"
        elif item.classification == ImportClassification.EXTERNAL:
            status = GraphEdgeResolutionStatus.UNRESOLVED
            confidence = ImpactConfidence.MEDIUM
            label = f"external:{label}"
        else:
            status = GraphEdgeResolutionStatus.UNRESOLVED
            confidence = ImpactConfidence.NONE

        edge = GraphEdge(
            edge_id=_edge_id(
                edge_type=GraphEdgeType.MODULE_IMPORT,
                source_node_id=source_id,
                target_node_id=None,
                unresolved_label=label,
            ),
            edge_type=GraphEdgeType.MODULE_IMPORT,
            source_node_id=source_id,
            target_node_id=None,
            repository_id=repository_id,
            revision=revision,
            resolution_status=status,
            confidence=confidence,
            unresolved_label=label,
            evidence=[evidence],
        )
        add_edge(edge)

    # Reference / call edges.
    for reference in references:
        source_node_id: str | None = None
        if reference.enclosing_symbol_id:
            source_node_id = _symbol_node_id(reference.enclosing_symbol_id)
            if source_node_id not in nodes_by_id and reference.enclosing_symbol_id:
                # Enclosing symbol should usually exist; if not, fall back to module.
                source_node_id = None
        if source_node_id is None and reference.module_id:
            source_node_id = _module_node_id(revision, reference.module_id)
            if source_node_id not in nodes_by_id:
                add_node(
                    GraphNode(
                        node_id=source_node_id,
                        kind=GraphNodeKind.MODULE,
                        name=reference.module_id.split(".")[-1],
                        qualname=reference.module_id,
                        module_id=reference.module_id,
                        file_path=reference.file_path,
                        revision=revision,
                        repository_id=repository_id,
                    )
                )

        if source_node_id is None:
            add_observation(
                UnresolvedGraphObservation(
                    observation_id=_observation_id(
                        kind="reference_without_source",
                        file_path=reference.file_path,
                        label=reference.name,
                        line=reference.line,
                    ),
                    kind="reference_without_source",
                    repository_id=repository_id,
                    revision=revision,
                    source_file_path=reference.file_path,
                    label=reference.name,
                    explanation="Reference lacks a stable source node",
                    evidence=[
                        GraphEdgeEvidence(
                            source_file_path=reference.file_path,
                            start_line=reference.line,
                            start_col=reference.start_col,
                            end_line=reference.end_line,
                            end_col=reference.end_col,
                            expression=reference.expression,
                            explanation=reference.resolution_explanation,
                        )
                    ],
                )
            )
            continue

        evidence = GraphEdgeEvidence(
            source_file_path=reference.file_path,
            start_line=reference.line,
            start_col=reference.start_col,
            end_line=reference.end_line,
            end_col=reference.end_col,
            expression=reference.expression or reference.name,
            explanation=reference.resolution_explanation,
            method="reference_extraction",
        )

        if reference.kind == SymbolReferenceKind.CALL:
            edge_type = _edge_type_for_call(reference.call_kind)
        else:
            edge_type = GraphEdgeType.SYMBOL_REFERENCE

        resolution = _resolution_status_for_reference(reference)
        confidence = _confidence_from_reference(reference)
        target_id: str | None = None
        unresolved_label: str | None = None

        if (
            resolution == GraphEdgeResolutionStatus.RESOLVED
            and reference.target_symbol_id
        ):
            target_id = _symbol_node_id(reference.target_symbol_id)
            if target_id not in nodes_by_id:
                # Do not invent symbol nodes.
                unresolved_label = reference.target_symbol_id
                target_id = None
                resolution = GraphEdgeResolutionStatus.UNRESOLVED
                confidence = ImpactConfidence.LOW
        elif (
            resolution == GraphEdgeResolutionStatus.RESOLVED
            and reference.target_module_id
            and not reference.target_symbol_id
        ):
            target_id = _module_node_id(revision, reference.target_module_id)
            if target_id not in nodes_by_id:
                unresolved_label = reference.target_module_id
                target_id = None
                resolution = GraphEdgeResolutionStatus.UNRESOLVED
        else:
            unresolved_label = reference.name
            target_id = None

        # Skip pure name loads that are unresolved noise without a call? Keep them
        # as unresolved symbol_reference edges for honesty when they were emitted.
        edge = GraphEdge(
            edge_id=_edge_id(
                edge_type=edge_type,
                source_node_id=source_node_id,
                target_node_id=target_id,
                unresolved_label=unresolved_label if target_id is None else None,
            ),
            edge_type=edge_type,
            source_node_id=source_node_id,
            target_node_id=target_id,
            repository_id=repository_id,
            revision=revision,
            resolution_status=resolution,
            confidence=confidence,
            unresolved_label=unresolved_label if target_id is None else None,
            evidence=[evidence],
        )
        add_edge(edge)

    nodes = sorted(
        nodes_by_id.values(),
        key=lambda item: (item.kind.value, item.qualname or item.name, item.node_id),
    )
    edges = sorted(
        edges_by_id.values(),
        key=lambda item: (
            item.edge_type.value,
            item.source_node_id,
            item.target_node_id or "",
            item.unresolved_label or "",
            item.edge_id,
        ),
    )
    observations = sorted(
        observations_by_id.values(),
        key=lambda item: (
            item.kind,
            item.source_file_path or "",
            item.label,
            item.observation_id,
        ),
    )
    unresolved_edge_count = sum(
        1
        for edge in edges
        if edge.resolution_status != GraphEdgeResolutionStatus.RESOLVED
        or edge.target_node_id is None
    )

    return DependencyGraph(
        repository_id=repository_id,
        revision=revision,
        nodes=nodes,
        edges=edges,
        unresolved_observations=observations,
        node_count=len(nodes),
        edge_count=len(edges),
        unresolved_edge_count=unresolved_edge_count,
        limitations=limitations,
    )
