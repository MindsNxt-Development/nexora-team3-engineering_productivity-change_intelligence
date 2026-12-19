"""Find reverse importers and callers of changed symbols.

Graph edges are preferred. When a language cannot be parsed, a bounded text
search for the symbol name is recorded at lower confidence.
"""

from __future__ import annotations

import ast
import re
from typing import Any

from app.change_intelligence.schemas.dependency_graph import (
    DependencyGraph,
    GraphEdgeType,
)
from app.change_intelligence.schemas.impact import (
    ImpactConfidence,
    ImpactEffectKind,
    ImpactEvidenceReference,
    ImpactFinding,
    ImpactRelationshipKind,
)

_CALL_EDGES = {
    GraphEdgeType.FUNCTION_CALL,
    GraphEdgeType.METHOD_CALL,
    GraphEdgeType.CLASS_INSTANTIATION,
    GraphEdgeType.SYMBOL_REFERENCE,
}
_IDENT = re.compile(r"\b([A-Za-z_][\w]*)\b")
_MAX_TEXT_SEARCH_FILES = 40


def _finding_id(*parts: str) -> str:
    return "caller:" + ":".join(parts)


def callers_from_graph(
    graph: DependencyGraph | None,
    changed_symbols: list[tuple[str, str]],
) -> list[ImpactFinding]:
    """Return one-hop reverse call/reference/import findings from the head graph."""
    if graph is None or not changed_symbols:
        return []
    nodes = {node.node_id: node for node in graph.nodes}
    wanted_names = {name for _, name in changed_symbols if name}
    wanted_paths = {path for path, _ in changed_symbols if path}
    findings: list[ImpactFinding] = []
    seen: set[tuple[str, str, str]] = set()
    for edge in graph.edges:
        target = nodes.get(edge.target_node_id or "")
        source = nodes.get(edge.source_node_id)
        if source is None:
            continue
        target_name = None if target is None else (target.name or "")
        target_path = None if target is None else (target.file_path or "")
        matched = False
        if target is not None and target_name in wanted_names:
            if not wanted_paths or not target_path or target_path in wanted_paths:
                matched = True
        if edge.edge_type == GraphEdgeType.MODULE_IMPORT and target_path in wanted_paths:
            matched = True
        if not matched:
            continue
        caller_path = source.file_path or ""
        if not caller_path or caller_path in wanted_paths and target_path == caller_path:
            if caller_path in wanted_paths and (target_path or "") == caller_path:
                continue
        key = (caller_path, target_name or target_path or "", edge.edge_type.value)
        if key in seen:
            continue
        seen.add(key)
        relationship = (
            ImpactRelationshipKind.CONFIRMED_IMPORT
            if edge.edge_type == GraphEdgeType.MODULE_IMPORT
            else (
                ImpactRelationshipKind.CONFIRMED_CALL
                if edge.edge_type in {
                    GraphEdgeType.FUNCTION_CALL,
                    GraphEdgeType.METHOD_CALL,
                    GraphEdgeType.CLASS_INSTANTIATION,
                }
                else ImpactRelationshipKind.SYMBOL_REFERENCE
            )
        )
        findings.append(
            ImpactFinding(
                finding_id=_finding_id(caller_path, target_name or "module", edge.edge_id),
                impacted_path=caller_path,
                relationship_kind=relationship,
                confidence=ImpactConfidence.HIGH
                if edge.edge_type != GraphEdgeType.SYMBOL_REFERENCE
                else ImpactConfidence.MEDIUM,
                explanation=(
                    f"{caller_path} uses changed symbol "
                    f"{target_name or target_path} via {edge.edge_type.value}."
                ),
                evidence=[
                    ImpactEvidenceReference(
                        source_file_path=caller_path,
                        target_file_path=target_path,
                        symbol_name=target_name,
                        relationship_kind=relationship,
                        method="reverse_symbol_caller",
                        revision=graph.revision,
                        explanation=edge.evidence[0].expression if edge.evidence else None,
                    )
                ],
                changed_path=target_path or next(iter(wanted_paths), None),
                depth=1,
                impact_effect=ImpactEffectKind.DIRECT,
                resolution_status=edge.resolution_status.value,
            )
        )
    return findings


def python_callers_in_source(
    path: str,
    source: str,
    symbol_names: set[str],
) -> list[tuple[str, str]]:
    """Return (caller symbol, callee name) pairs found by AST walk."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    found: list[tuple[str, str]] = []

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = ["<module>"]

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            name = None
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                name = node.func.attr
            if name and name in symbol_names:
                found.append((self.stack[-1], name))
            self.generic_visit(node)

    _Visitor().visit(tree)
    return found


def text_search_callers(
    contents: dict[str, str | None],
    *,
    symbol_names: set[str],
    exclude_paths: set[str],
) -> list[ImpactFinding]:
    findings: list[ImpactFinding] = []
    searched = 0
    for path, body in sorted(contents.items()):
        if searched >= _MAX_TEXT_SEARCH_FILES:
            break
        if not body or path in exclude_paths:
            continue
        searched += 1
        hits = {name for name in symbol_names if re.search(rf"\b{re.escape(name)}\b", body)}
        for name in sorted(hits):
            findings.append(
                ImpactFinding(
                    finding_id=_finding_id(path, name, "text"),
                    impacted_path=path,
                    relationship_kind=ImpactRelationshipKind.POSSIBLE_DEPENDENCY,
                    confidence=ImpactConfidence.LOW,
                    explanation=(
                        f"{path} contains the symbol name {name}; "
                        "language-agnostic text search, lower confidence."
                    ),
                    evidence=[
                        ImpactEvidenceReference(
                            source_file_path=path,
                            symbol_name=name,
                            relationship_kind=ImpactRelationshipKind.POSSIBLE_DEPENDENCY,
                            method="symbol_text_search",
                            explanation="language-agnostic text search",
                        )
                    ],
                    changed_path=None,
                    depth=1,
                    impact_effect=ImpactEffectKind.DIRECT,
                    limitations=["text search fallback"],
                )
            )
    return findings


def merge_caller_findings(
    existing: list[ImpactFinding],
    extra: list[ImpactFinding],
) -> list[ImpactFinding]:
    seen = {
        (item.impacted_path, item.changed_path, item.relationship_kind.value, item.explanation)
        for item in existing
    }
    merged = list(existing)
    for item in extra:
        key = (
            item.impacted_path,
            item.changed_path,
            item.relationship_kind.value,
            item.explanation,
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


def changed_symbol_pairs(change_summary: Any) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in getattr(change_summary, "symbol_changes", []) or []:
        path = str(getattr(item, "file_path", "") or "")
        name = str(getattr(item, "name", "") or "")
        if path and name:
            pairs.append((path, name))
    return pairs
