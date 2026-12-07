"""Phase 5.3.6 dependency graph contracts.

Separate from impact findings and traversal. Unresolved relationships do not
invent target nodes.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.impact import ImpactConfidence


class GraphNodeKind(StrEnum):
    MODULE = "module"
    PACKAGE = "package"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    OTHER_SYMBOL = "other_symbol"


class GraphEdgeType(StrEnum):
    MODULE_IMPORT = "module_import"
    SYMBOL_REFERENCE = "symbol_reference"
    FUNCTION_CALL = "function_call"
    METHOD_CALL = "method_call"
    CLASS_INSTANTIATION = "class_instantiation"


class GraphEdgeResolutionStatus(StrEnum):
    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"
    UNSUPPORTED = "unsupported"


class GraphNode(CanonicalContext):
    node_id: str = Field(min_length=1)
    kind: GraphNodeKind
    name: str = Field(min_length=1)
    qualname: str | None = None
    module_id: str | None = None
    file_path: str | None = None
    symbol_id: str | None = None
    revision: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)


class GraphEdgeEvidence(CanonicalContext):
    source_file_path: str = Field(min_length=1)
    start_line: int | None = Field(default=None, ge=1)
    start_col: int | None = Field(default=None, ge=0)
    end_line: int | None = Field(default=None, ge=1)
    end_col: int | None = Field(default=None, ge=0)
    expression: str | None = None
    explanation: str | None = None
    method: str = Field(default="python_ast_graph", min_length=1)


class GraphEdge(CanonicalContext):
    edge_id: str = Field(min_length=1)
    edge_type: GraphEdgeType
    source_node_id: str = Field(min_length=1)
    target_node_id: str | None = None
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    resolution_status: GraphEdgeResolutionStatus
    confidence: ImpactConfidence
    unresolved_label: str | None = None
    evidence: list[GraphEdgeEvidence] = Field(default_factory=list)


class UnresolvedGraphObservation(CanonicalContext):
    """Explicit non-edge observation when no stable source node exists."""

    observation_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    source_file_path: str | None = None
    label: str = Field(min_length=1)
    explanation: str = Field(min_length=1)
    evidence: list[GraphEdgeEvidence] = Field(default_factory=list)


class DependencyGraph(CanonicalContext):
    """Deterministic directed dependency graph for one repository revision."""

    schema_version: Literal["5.3.6"] = "5.3.6"
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)
    unresolved_observations: list[UnresolvedGraphObservation] = Field(
        default_factory=list
    )
    node_count: int = Field(ge=0, default=0)
    edge_count: int = Field(ge=0, default=0)
    unresolved_edge_count: int = Field(ge=0, default=0)
    limitations: list[str] = Field(default_factory=list)
