"""Phase 5.4.2–5.4.4 — direct and transitive reverse-dependency impact.

Phase 5.4.1 hardening:
- Deleted modules/symbols use the base graph for dependents (revision-isolated).
- Head unresolved edges that still reference deleted components become findings.
- Reverse adjacency and seed queues are sorted for deterministic traversal.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from hashlib import sha1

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
    DependencyPathHop,
    ImpactConfidence,
    ImpactEffectKind,
    ImpactEvidenceReference,
    ImpactFinding,
    ImpactRelationshipKind,
)
from app.change_intelligence.schemas.repository_impact import (
    BaseHeadChangeSummary,
    FileRevisionChangeKind,
    SymbolRevisionChangeKind,
    TraversalCompleteness,
    TraversalLimits,
    TraversalReport,
    UnresolvedDependencyNote,
)


@dataclass
class _Visit:
    node_id: str
    depth: int
    path: list[DependencyPathHop] = field(default_factory=list)
    via_edge: GraphEdge | None = None
    seed_path: str | None = None


def _finding_id(*parts: str) -> str:
    digest = sha1("|".join(parts).encode()).hexdigest()[:16]
    return f"impact:{digest}"


def _edge_relationship(edge: GraphEdge) -> ImpactRelationshipKind:
    if edge.resolution_status == GraphEdgeResolutionStatus.UNRESOLVED:
        return ImpactRelationshipKind.UNRESOLVED_DEPENDENCY
    if edge.resolution_status == GraphEdgeResolutionStatus.AMBIGUOUS:
        return ImpactRelationshipKind.POSSIBLE_DEPENDENCY
    if edge.resolution_status == GraphEdgeResolutionStatus.UNSUPPORTED:
        return ImpactRelationshipKind.UNSUPPORTED_ANALYSIS
    if edge.edge_type == GraphEdgeType.MODULE_IMPORT:
        return ImpactRelationshipKind.CONFIRMED_IMPORT
    if edge.edge_type in {
        GraphEdgeType.FUNCTION_CALL,
        GraphEdgeType.METHOD_CALL,
        GraphEdgeType.CLASS_INSTANTIATION,
    }:
        return ImpactRelationshipKind.CONFIRMED_CALL
    return ImpactRelationshipKind.SYMBOL_REFERENCE


def _edge_confidence(edge: GraphEdge) -> ImpactConfidence:
    if edge.resolution_status == GraphEdgeResolutionStatus.RESOLVED:
        if edge.edge_type == GraphEdgeType.MODULE_IMPORT:
            return ImpactConfidence.HIGH
        return edge.confidence if edge.confidence else ImpactConfidence.MEDIUM
    if edge.resolution_status == GraphEdgeResolutionStatus.AMBIGUOUS:
        return ImpactConfidence.LOW
    return ImpactConfidence.NONE


def _build_indexes(
    graph: DependencyGraph,
) -> tuple[
    dict[str, GraphNode],
    dict[str, list[tuple[GraphEdge, str]]],
    list[UnresolvedDependencyNote],
]:
    """Return node map, reverse adjacency (target -> [(edge, source)]), unresolved notes."""
    nodes = {n.node_id: n for n in graph.nodes}
    reverse: dict[str, list[tuple[GraphEdge, str]]] = defaultdict(list)
    unresolved: list[UnresolvedDependencyNote] = []

    for edge in sorted(
        graph.edges,
        key=lambda e: (e.edge_id, e.source_node_id, e.target_node_id or ""),
    ):
        if edge.target_node_id is None:
            unresolved.append(
                UnresolvedDependencyNote(
                    label=edge.unresolved_label or edge.edge_id,
                    source_file_path=(
                        edge.evidence[0].source_file_path if edge.evidence else None
                    ),
                    edge_id=edge.edge_id,
                    resolution_status=edge.resolution_status.value,
                    explanation=(
                        f"Graph edge {edge.edge_id} has no target node "
                        f"({edge.resolution_status.value}); not traversed as a "
                        f"resolved dependency."
                    ),
                )
            )
            continue
        reverse[edge.target_node_id].append((edge, edge.source_node_id))

    # Deterministic neighbor order.
    for target_id in reverse:
        reverse[target_id].sort(key=lambda pair: (pair[0].edge_id, pair[1]))
    return nodes, reverse, unresolved


def _path_module_index(
    graph: DependencyGraph,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """file_path → node_id, module_id → node_id, file_path → module_id for modules."""
    path_to_node: dict[str, str] = {}
    module_to_node: dict[str, str] = {}
    path_to_module: dict[str, str] = {}
    for node in graph.nodes:
        if node.kind not in {GraphNodeKind.MODULE, GraphNodeKind.PACKAGE}:
            continue
        if node.file_path:
            path_to_node[node.file_path] = node.node_id
            if node.module_id:
                path_to_module[node.file_path] = node.module_id
        if node.module_id:
            module_to_node[node.module_id] = node.node_id
    return path_to_node, module_to_node, path_to_module


def _stable_key(symbol: CodeSymbol) -> str:
    module = symbol.module_id or symbol.file_path
    qual = symbol.qualname or symbol.name
    return f"{module}|{qual}|{symbol.kind.value}"


def _seed_node_ids(
    *,
    graph: DependencyGraph,
    change_summary: BaseHeadChangeSummary,
    head_symbols: list[CodeSymbol],
) -> dict[str, str]:
    """Map head seed node_id → changed_path (added/modified components only)."""
    path_to_module_nodes, _, _ = _path_module_index(graph)
    symbol_id_to_node = {
        n.symbol_id: n.node_id for n in graph.nodes if n.symbol_id
    }
    head_by_stable = {_stable_key(s): s for s in head_symbols}

    seeds: dict[str, str] = {}

    for file_change in change_summary.file_changes:
        # Deleted paths are handled via base-graph + unresolved matching.
        if file_change.change_kind not in {
            FileRevisionChangeKind.ADDED,
            FileRevisionChangeKind.MODIFIED,
        }:
            continue
        node_id = path_to_module_nodes.get(file_change.path)
        if node_id:
            seeds[node_id] = file_change.path

    for sym_change in change_summary.symbol_changes:
        if sym_change.change_kind == SymbolRevisionChangeKind.DELETED:
            # File may still exist — seed remaining module for reverse walk.
            if sym_change.file_path in change_summary.deleted_files:
                continue
            node_id = path_to_module_nodes.get(sym_change.file_path)
            if node_id:
                seeds.setdefault(node_id, sym_change.file_path)
            continue
        head_sym = head_by_stable.get(sym_change.stable_key)
        if head_sym is None:
            continue
        node_id = symbol_id_to_node.get(head_sym.symbol_id)
        if node_id:
            seeds[node_id] = sym_change.file_path
        module_node = path_to_module_nodes.get(sym_change.file_path)
        if module_node:
            seeds.setdefault(module_node, sym_change.file_path)

    return seeds


def _strip_classification_prefix(label: str) -> tuple[str, str | None]:
    """Return (bare_label, classification_hint)."""
    for prefix in ("stdlib:", "external:"):
        if label.startswith(prefix):
            return label[len(prefix) :], prefix[:-1]
    return label, None


def _labels_match_deleted(
    label: str,
    *,
    deleted_module_ids: set[str],
    deleted_paths: set[str],
    deleted_symbol_quals: set[str],
) -> str | None:
    """Return matched deleted path/module/qual if label evidence is sufficient."""
    bare, kind = _strip_classification_prefix(label)
    if kind in {"stdlib", "external"}:
        return None  # never treat stdlib/external as deleted internals
    if bare in deleted_module_ids:
        return bare
    if bare in deleted_paths:
        return bare
    normalized = bare.replace("/", ".")
    if normalized in deleted_module_ids:
        return normalized
    for path in deleted_paths:
        module_guess = path[:-3].replace("/", ".") if path.endswith(".py") else path
        if bare == module_guess or normalized == module_guess:
            return path
    # Exact symbol qualname only — avoid weak suffix matches that invent impact.
    if bare in deleted_symbol_quals:
        return bare
    return None


def analyze_impact(
    *,
    repository_id: str,
    graph: DependencyGraph,
    change_summary: BaseHeadChangeSummary,
    head_symbols: list[CodeSymbol],
    limits: TraversalLimits | None = None,
    base_graph: DependencyGraph | None = None,
    base_symbols: list[CodeSymbol] | None = None,
) -> tuple[list[ImpactFinding], TraversalReport, list[UnresolvedDependencyNote]]:
    """Produce direct + indirect impact findings via reverse-dependency BFS.

    ``graph`` is the head revision graph. ``base_graph`` is optional and used only
    for deleted-component dependents — node ids are never mixed across revisions.
    """
    _ = repository_id
    limits = limits or TraversalLimits()
    base_symbols = base_symbols or []
    nodes, reverse, unresolved_notes = _build_indexes(graph)
    seeds = _seed_node_ids(
        graph=graph, change_summary=change_summary, head_symbols=head_symbols
    )

    findings: list[ImpactFinding] = []
    # Dedup: (impacted_node_or_path, changed_path, relationship) → min depth finding.
    best_keys: dict[tuple[str, str, str], ImpactFinding] = {}

    def _record(finding: ImpactFinding, key: tuple[str, str, str]) -> None:
        prior = best_keys.get(key)
        if prior is not None and (prior.depth or 0) <= (finding.depth or 0):
            return
        best_keys[key] = finding

    # Depth-0 findings for changed components present on head.
    for seed_id, changed_path in sorted(seeds.items()):
        node = nodes.get(seed_id)
        if node is None:
            continue
        symbol = _symbol_for_node(node, head_symbols)
        finding = ImpactFinding(
            finding_id=_finding_id("changed", seed_id, changed_path),
            impacted_path=node.file_path or changed_path,
            impacted_symbol=symbol,
            relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
            confidence=ImpactConfidence.HIGH,
            explanation=(
                f"Component '{node.qualname or node.name}' changed between "
                f"base and head."
            ),
            evidence=[
                ImpactEvidenceReference(
                    source_file_path=changed_path,
                    target_file_path=node.file_path,
                    symbol_name=node.qualname or node.name,
                    relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
                    method="base_head_change_seed",
                    revision=graph.revision,
                    explanation="Seed from base/head change detection (head graph)",
                )
            ],
            changed_path=changed_path,
            depth=0,
            impact_effect=ImpactEffectKind.DIRECT,
            dependency_path=[],
            resolution_status="resolved",
            limitations=[],
        )
        _record(finding, (seed_id, changed_path, finding.relationship_kind.value))

    deleted_findings, deleted_notes, deleted_limits = _deleted_component_impact(
        head_graph=graph,
        head_nodes=nodes,
        change_summary=change_summary,
        base_graph=base_graph,
        base_symbols=base_symbols,
        head_symbols=head_symbols,
        unresolved_notes=unresolved_notes,
    )
    for finding in deleted_findings:
        key = (
            finding.impacted_path,
            finding.changed_path or "",
            finding.relationship_kind.value,
        )
        _record(finding, key)
    unresolved_notes = list(unresolved_notes) + deleted_notes

    limit_notes: list[str] = list(deleted_limits)
    truncated = False
    completeness = TraversalCompleteness.COMPLETE
    unresolved_encounters = len(unresolved_notes)
    max_depth_reached = 0
    nodes_visited = len(seeds)

    if not seeds and not deleted_findings:
        has_changes = bool(
            change_summary.added_files
            or change_summary.modified_files
            or change_summary.deleted_files
            or change_summary.symbol_changes
        )
        report = TraversalReport(
            completeness=(
                TraversalCompleteness.INCOMPLETE_GRAPH
                if has_changes
                else TraversalCompleteness.COMPLETE
            ),
            max_depth_configured=limits.max_depth,
            max_nodes_configured=limits.max_nodes,
            nodes_visited=0,
            max_depth_reached=0,
            truncated=False,
            unresolved_edge_encounters=len(unresolved_notes),
            limitations=(
                [
                    "No traversable seeds for changed components "
                    "(insufficient graph evidence)."
                ]
                if has_changes
                else []
            )
            + list(dict.fromkeys(limit_notes)),
        )
        findings = sorted(
            best_keys.values(),
            key=lambda item: (
                item.depth or 0,
                item.impacted_path,
                item.relationship_kind.value,
                item.finding_id,
            ),
        )
        return findings, report, _dedupe_unresolved(unresolved_notes)

    # Classify unresolved notes into coverage-oriented limitations (not silent).
    class_counts = _unresolved_classification_counts(unresolved_notes)
    for name, count in sorted(class_counts.items()):
        if count:
            limit_notes.append(
                f"Unresolved/non-traversed dependencies ({name}): {count}"
            )

    queue: deque[_Visit] = deque(
        _Visit(node_id=seed_id, depth=0, path=[], seed_path=changed_path)
        for seed_id, changed_path in sorted(seeds.items())
    )
    visited_depth: dict[str, int] = {seed_id: 0 for seed_id in seeds}
    nodes_visited = len(visited_depth)

    while queue:
        current = queue.popleft()
        if current.depth >= limits.max_depth:
            if reverse.get(current.node_id):
                truncated = True
                completeness = TraversalCompleteness.DEPTH_LIMITED
                limit_notes.append(
                    f"Traversal depth limit {limits.max_depth} reached at "
                    f"{current.node_id}"
                )
            continue

        for edge, dependent_id in reverse.get(current.node_id, []):
            if edge.resolution_status != GraphEdgeResolutionStatus.RESOLVED:
                unresolved_encounters += 1
                continue
            if dependent_id not in nodes:
                continue

            next_depth = current.depth + 1
            prior = visited_depth.get(dependent_id)
            if prior is not None and prior <= next_depth:
                continue
            if nodes_visited >= limits.max_nodes and dependent_id not in visited_depth:
                truncated = True
                completeness = TraversalCompleteness.NODE_LIMITED
                limit_notes.append(
                    f"Traversal node limit {limits.max_nodes} reached; "
                    f"skipped further dependents"
                )
                continue

            hop = DependencyPathHop(
                from_node_id=dependent_id,
                to_node_id=current.node_id,
                edge_id=edge.edge_id,
                edge_type=edge.edge_type.value,
                from_file_path=nodes[dependent_id].file_path,
                to_file_path=nodes[current.node_id].file_path,
                explanation=(
                    f"{edge.edge_type.value} dependency "
                    f"({edge.resolution_status.value})"
                ),
            )
            new_path = [hop, *current.path]
            visited_depth[dependent_id] = next_depth
            nodes_visited = len(visited_depth)
            max_depth_reached = max(max_depth_reached, next_depth)

            dep_node = nodes[dependent_id]
            effect = (
                ImpactEffectKind.DIRECT
                if next_depth == 1
                else ImpactEffectKind.INDIRECT
            )
            rel = _edge_relationship(edge)
            evidence = [
                ImpactEvidenceReference(
                    source_file_path=ev.source_file_path,
                    target_file_path=nodes[current.node_id].file_path,
                    symbol_name=dep_node.qualname or dep_node.name,
                    relationship_kind=rel,
                    start_line=ev.start_line,
                    end_line=ev.end_line,
                    method="python_ast_reverse_traversal",
                    revision=graph.revision,
                    explanation=ev.expression or ev.explanation,
                )
                for ev in edge.evidence
            ] or [
                ImpactEvidenceReference(
                    source_file_path=dep_node.file_path,
                    target_file_path=nodes[current.node_id].file_path,
                    symbol_name=dep_node.qualname or dep_node.name,
                    relationship_kind=rel,
                    method="python_ast_reverse_traversal",
                    revision=graph.revision,
                    explanation=hop.explanation,
                )
            ]
            finding = ImpactFinding(
                finding_id=_finding_id(
                    dependent_id,
                    current.seed_path or "",
                    str(next_depth),
                    rel.value,
                ),
                impacted_path=dep_node.file_path or dep_node.name,
                impacted_symbol=_symbol_for_node(dep_node, head_symbols),
                relationship_kind=rel,
                confidence=_edge_confidence(edge),
                explanation=(
                    f"{'Direct' if effect == ImpactEffectKind.DIRECT else 'Indirect'} "
                    f"impact: '{dep_node.qualname or dep_node.name}' depends on "
                    f"changed '{current.seed_path}' via {edge.edge_type.value} "
                    f"(depth {next_depth})."
                ),
                evidence=evidence,
                changed_path=current.seed_path,
                depth=next_depth,
                impact_effect=effect,
                dependency_path=new_path,
                resolution_status=edge.resolution_status.value,
                limitations=[],
            )
            _record(
                finding,
                (dependent_id, current.seed_path or "", rel.value),
            )
            queue.append(
                _Visit(
                    node_id=dependent_id,
                    depth=next_depth,
                    path=new_path,
                    via_edge=edge,
                    seed_path=current.seed_path,
                )
            )

    if graph.unresolved_observations:
        limit_notes.append(
            f"{len(graph.unresolved_observations)} unresolved graph observation(s) "
            "excluded from resolved traversal"
        )
        if completeness == TraversalCompleteness.COMPLETE:
            completeness = TraversalCompleteness.INCOMPLETE_GRAPH

    findings = sorted(
        best_keys.values(),
        key=lambda item: (
            item.depth or 0,
            item.impacted_path,
            item.relationship_kind.value,
            item.finding_id,
        ),
    )
    report = TraversalReport(
        completeness=completeness,
        max_depth_configured=limits.max_depth,
        max_nodes_configured=limits.max_nodes,
        nodes_visited=nodes_visited,
        max_depth_reached=max_depth_reached,
        truncated=truncated,
        unresolved_edge_encounters=unresolved_encounters,
        limitations=list(dict.fromkeys(limit_notes)),
    )
    return findings, report, _dedupe_unresolved(unresolved_notes)


def _deleted_component_impact(
    *,
    head_graph: DependencyGraph,
    head_nodes: dict[str, GraphNode],
    change_summary: BaseHeadChangeSummary,
    base_graph: DependencyGraph | None,
    base_symbols: list[CodeSymbol],
    head_symbols: list[CodeSymbol],
    unresolved_notes: list[UnresolvedDependencyNote],
) -> tuple[list[ImpactFinding], list[UnresolvedDependencyNote], list[str]]:
    """Impact for deleted files/symbols using base graph + head unresolved edges."""
    findings: list[ImpactFinding] = []
    extra_notes: list[UnresolvedDependencyNote] = []
    limits: list[str] = []

    deleted_paths = set(change_summary.deleted_files)
    deleted_symbol_changes = [
        s
        for s in change_summary.symbol_changes
        if s.change_kind == SymbolRevisionChangeKind.DELETED
    ]
    deleted_module_ids: set[str] = set()
    deleted_symbol_quals: set[str] = {
        (s.qualname or s.name) for s in deleted_symbol_changes
    }
    for path in deleted_paths:
        if path.endswith(".py"):
            deleted_module_ids.add(path[:-3].replace("/", "."))

    head_path_to_node, head_module_to_node, _ = _path_module_index(head_graph)

    # Depth-0 findings for deleted paths (evidence from base revision).
    for path in sorted(deleted_paths):
        base_rev = change_summary.base_revision
        findings.append(
            ImpactFinding(
                finding_id=_finding_id("deleted", path, base_rev),
                impacted_path=path,
                impacted_symbol=None,
                relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
                confidence=ImpactConfidence.HIGH,
                explanation=(
                    f"Path '{path}' deleted at head (present on base "
                    f"{base_rev[:12]}…)."
                ),
                evidence=[
                    ImpactEvidenceReference(
                        source_file_path=path,
                        relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
                        method="base_head_deleted_path",
                        revision=base_rev,
                        explanation="Deleted path from base/head change detection",
                    )
                ],
                changed_path=path,
                depth=0,
                impact_effect=ImpactEffectKind.DIRECT,
                dependency_path=[],
                resolution_status="resolved",
                limitations=[
                    "Deleted component is absent from the head dependency graph"
                ],
            )
        )

    for sym in deleted_symbol_changes:
        if sym.file_path in deleted_paths:
            continue  # covered by file deletion
        findings.append(
            ImpactFinding(
                finding_id=_finding_id(
                    "deleted_symbol",
                    sym.stable_key,
                    change_summary.base_revision,
                ),
                impacted_path=sym.file_path,
                impacted_symbol=_base_symbol_for_change(sym, base_symbols),
                relationship_kind=ImpactRelationshipKind.CHANGED_COMPONENT,
                confidence=ImpactConfidence.HIGH,
                explanation=sym.explanation,
                evidence=list(sym.evidence),
                changed_path=sym.file_path,
                depth=0,
                impact_effect=ImpactEffectKind.DIRECT,
                dependency_path=[],
                resolution_status="resolved",
                limitations=[],
            )
        )

    # Base-graph dependents of deleted modules (map to head by path/module_id).
    if base_graph is not None and deleted_paths:
        base_nodes, base_reverse, _ = _build_indexes(base_graph)
        _, _, base_path_to_module = _path_module_index(base_graph)
        deleted_module_ids.update(base_path_to_module.get(p, "") for p in deleted_paths)
        deleted_module_ids.discard("")

        for path in sorted(deleted_paths):
            base_node_id = None
            for node in base_graph.nodes:
                if (
                    node.file_path == path
                    and node.kind in {GraphNodeKind.MODULE, GraphNodeKind.PACKAGE}
                ):
                    base_node_id = node.node_id
                    if node.module_id:
                        deleted_module_ids.add(node.module_id)
                    break
            if base_node_id is None:
                limits.append(
                    f"Deleted path '{path}' has no module node on base graph; "
                    "base dependents not reverse-walked"
                )
                continue

            for edge, dep_id in base_reverse.get(base_node_id, []):
                if edge.resolution_status != GraphEdgeResolutionStatus.RESOLVED:
                    extra_notes.append(
                        UnresolvedDependencyNote(
                            label=edge.unresolved_label or edge.edge_id,
                            source_file_path=(
                                base_nodes[dep_id].file_path
                                if dep_id in base_nodes
                                else None
                            ),
                            edge_id=edge.edge_id,
                            resolution_status=edge.resolution_status.value,
                            explanation=(
                                f"Base dependent edge toward deleted '{path}' is "
                                f"{edge.resolution_status.value}; not promoted to "
                                "resolved head impact."
                            ),
                        )
                    )
                    continue
                dep_node = base_nodes.get(dep_id)
                if dep_node is None:
                    continue
                # Map to head without mixing node ids.
                head_dep_id = None
                if dep_node.file_path:
                    head_dep_id = head_path_to_node.get(dep_node.file_path)
                if head_dep_id is None and dep_node.module_id:
                    head_dep_id = head_module_to_node.get(dep_node.module_id)
                if head_dep_id is None:
                    limits.append(
                        f"Base dependent '{dep_node.file_path or dep_node.module_id}' "
                        f"of deleted '{path}' has no corresponding head module node"
                    )
                    continue
                head_dep = head_nodes[head_dep_id]
                rel = _edge_relationship(edge)
                findings.append(
                    ImpactFinding(
                        finding_id=_finding_id(
                            "base_dep",
                            head_dep_id,
                            path,
                            rel.value,
                        ),
                        impacted_path=head_dep.file_path or head_dep.name,
                        impacted_symbol=_symbol_for_node(head_dep, head_symbols),
                        relationship_kind=rel,
                        confidence=_edge_confidence(edge),
                        explanation=(
                            f"Direct impact: '{head_dep.qualname or head_dep.name}' "
                            f"depended on deleted '{path}' on base "
                            f"(mapped to head by path/module identity)."
                        ),
                        evidence=[
                            ImpactEvidenceReference(
                                source_file_path=dep_node.file_path,
                                target_file_path=path,
                                symbol_name=dep_node.qualname or dep_node.name,
                                relationship_kind=rel,
                                method="base_graph_reverse_deleted",
                                revision=base_graph.revision,
                                explanation=(
                                    "Resolved base-graph dependency toward deleted "
                                    "component; dependent mapped to head by stable path"
                                ),
                            ),
                            ImpactEvidenceReference(
                                source_file_path=head_dep.file_path,
                                target_file_path=path,
                                method="head_identity_map",
                                revision=head_graph.revision,
                                explanation="Head module identity matched by path/module_id",
                            ),
                        ],
                        changed_path=path,
                        depth=1,
                        impact_effect=ImpactEffectKind.DIRECT,
                        dependency_path=[
                            DependencyPathHop(
                                from_node_id=head_dep_id,
                                to_node_id=None,
                                edge_id=edge.edge_id,
                                edge_type=edge.edge_type.value,
                                from_file_path=head_dep.file_path,
                                to_file_path=path,
                                explanation=(
                                    "Base edge evidence; target absent on head"
                                ),
                            )
                        ],
                        resolution_status=edge.resolution_status.value,
                        limitations=[
                            "Dependency evidence taken from base revision; "
                            "deleted target has no head graph node"
                        ],
                    )
                )

    # Head unresolved edges that still reference deleted modules/symbols.
    for edge in sorted(head_graph.edges, key=lambda e: e.edge_id):
        if edge.target_node_id is not None:
            continue
        label = edge.unresolved_label or ""
        matched = _labels_match_deleted(
            label,
            deleted_module_ids=deleted_module_ids,
            deleted_paths=deleted_paths,
            deleted_symbol_quals=deleted_symbol_quals,
        )
        if matched is None:
            continue
        source = head_nodes.get(edge.source_node_id)
        if source is None:
            continue
        findings.append(
            ImpactFinding(
                finding_id=_finding_id(
                    "head_unresolved_deleted",
                    edge.edge_id,
                    matched,
                ),
                impacted_path=source.file_path or source.name,
                impacted_symbol=_symbol_for_node(source, head_symbols),
                relationship_kind=ImpactRelationshipKind.UNRESOLVED_DEPENDENCY,
                confidence=ImpactConfidence.LOW,
                explanation=(
                    f"Head component '{source.qualname or source.name}' still "
                    f"references deleted '{matched}' via unresolved "
                    f"{edge.edge_type.value} (label '{label}')."
                ),
                evidence=[
                    ImpactEvidenceReference(
                        source_file_path=ev.source_file_path or source.file_path,
                        target_file_path=matched if matched in deleted_paths else None,
                        symbol_name=source.qualname or source.name,
                        relationship_kind=ImpactRelationshipKind.UNRESOLVED_DEPENDENCY,
                        start_line=ev.start_line,
                        end_line=ev.end_line,
                        method="head_unresolved_deleted_match",
                        revision=head_graph.revision,
                        explanation=ev.expression or label,
                    )
                    for ev in edge.evidence
                ]
                or [
                    ImpactEvidenceReference(
                        source_file_path=source.file_path,
                        relationship_kind=ImpactRelationshipKind.UNRESOLVED_DEPENDENCY,
                        method="head_unresolved_deleted_match",
                        revision=head_graph.revision,
                        explanation=f"unresolved_label={label}",
                    )
                ],
                changed_path=matched if matched in deleted_paths else (
                    next(
                        (
                            s.file_path
                            for s in deleted_symbol_changes
                            if (s.qualname or s.name) == matched
                        ),
                        matched,
                    )
                ),
                depth=1,
                impact_effect=ImpactEffectKind.DIRECT,
                dependency_path=[],
                resolution_status=edge.resolution_status.value,
                limitations=[
                    "Impact claimed only as unresolved reference to a deleted "
                    "component — relationship is not resolved on head"
                ],
            )
        )

    if deleted_paths and base_graph is None:
        limits.append(
            "Base dependency graph unavailable — deleted-module dependents "
            "could not be reverse-walked from base"
        )

    # Ensure unresolved notes about deleted matches are not silent.
    for note in unresolved_notes:
        matched = _labels_match_deleted(
            note.label,
            deleted_module_ids=deleted_module_ids,
            deleted_paths=deleted_paths,
            deleted_symbol_quals=deleted_symbol_quals,
        )
        if matched is not None:
            limits.append(
                f"Unresolved dependency '{note.label}' may reference deleted "
                f"'{matched}' (source={note.source_file_path})"
            )

    return findings, extra_notes, list(dict.fromkeys(limits))


def _unresolved_classification_counts(
    notes: list[UnresolvedDependencyNote],
) -> dict[str, int]:
    counts = {"stdlib": 0, "external": 0, "ambiguous": 0, "unresolved": 0, "other": 0}
    for note in notes:
        label = note.label or ""
        status = (note.resolution_status or "").lower()
        if label.startswith("stdlib:") or "stdlib" in status:
            counts["stdlib"] += 1
        elif label.startswith("external:"):
            counts["external"] += 1
        elif status == "ambiguous" or label.startswith("ambiguous"):
            counts["ambiguous"] += 1
        elif status in {"unresolved", "unsupported"} or status == "":
            counts["unresolved"] += 1
        else:
            counts["other"] += 1
    return counts


def _dedupe_unresolved(
    notes: list[UnresolvedDependencyNote],
) -> list[UnresolvedDependencyNote]:
    seen: set[str] = set()
    out: list[UnresolvedDependencyNote] = []
    for note in sorted(
        notes,
        key=lambda n: (n.edge_id or "", n.label, n.source_file_path or ""),
    ):
        key = f"{note.edge_id}|{note.label}|{note.source_file_path}"
        if key in seen:
            continue
        seen.add(key)
        out.append(note)
    return out


def _base_symbol_for_change(
    change, base_symbols: list[CodeSymbol]
) -> CodeSymbol | None:
    if change.base_symbol_id:
        for symbol in base_symbols:
            if symbol.symbol_id == change.base_symbol_id:
                return symbol
    return None


def _symbol_for_node(
    node: GraphNode, head_symbols: list[CodeSymbol]
) -> CodeSymbol | None:
    if node.symbol_id:
        for symbol in head_symbols:
            if symbol.symbol_id == node.symbol_id:
                return symbol
    return None
