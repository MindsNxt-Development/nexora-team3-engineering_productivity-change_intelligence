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


# PEP 249 DB-API / common DB driver cursor+connection methods. Used only to
# avoid reporting ordinary database API calls as unresolved *internal* deps
# when the receiver type cannot be resolved statically.
_DB_API_CORE_METHODS = frozenset(
    {
        "commit",
        "rollback",
        "execute",
        "executemany",
        "fetchone",
        "fetchmany",
        "fetchall",
        "nextset",
        "setinputsizes",
        "setoutputsize",
        "callproc",
        "executescript",
    }
)
_DB_API_CONTEXTUAL_METHODS = frozenset(
    {
        "close",
        "cursor",
        "create_function",
        "create_aggregate",
        "create_collation",
        "backup",
        "interrupt",
        "iterdump",
    }
)
_DB_API_CONTEXT_TOKENS = frozenset(
    {
        "cursor",
        "connection",
        "conn",
        "db",
        "database",
        "sqlite",
        "sqlalchemy",
        "session",
        "execute",
        "executemany",
    }
)

# Common list/dict/set/tuple methods. Only remapped to external:builtin when the
# receiver expression supports a container interpretation — never by method name alone.
_CONTAINER_LIST_METHODS = frozenset(
    {
        "append",
        "extend",
        "insert",
        "remove",
        "pop",
        "clear",
        "sort",
        "reverse",
        "copy",
        "count",
        "index",
    }
)
_CONTAINER_DICT_METHODS = frozenset(
    {
        "get",
        "setdefault",
        "update",
        "pop",
        "popitem",
        "keys",
        "values",
        "items",
        "clear",
        "copy",
    }
)
_CONTAINER_SET_METHODS = frozenset(
    {
        "add",
        "discard",
        "remove",
        "pop",
        "clear",
        "update",
        "union",
        "intersection",
        "difference",
        "copy",
    }
)
_CONTAINER_RECEIVER_TOKENS = frozenset(
    {
        "list",
        "lists",
        "dict",
        "dicts",
        "map",
        "maps",
        "mapping",
        "set",
        "sets",
        "params",
        "parameters",
        "args",
        "kwargs",
        "options",
        "config",
        "configs",
        "settings",
        "cache",
        "buffer",
        "buffers",
        "queue",
        "queues",
        "stack",
        "stacks",
        "items",
        "values",
        "keys",
        "rows",
        "results",
        "clauses",
        "parts",
        "pieces",
        "chunks",
        "fields",
        "names",
        "paths",
        "entries",
        "data",
        "payload",
        "payloads",
        "tokens",
        "nodes",
        "edges",
        "children",
        "parents",
        "seen",
        "visited",
        "bucket",
        "buckets",
        "collection",
        "collections",
        "array",
        "arrays",
    }
)


def _call_method_basename(reference: SymbolReference) -> str | None:
    """Best-effort method/function basename from a call reference."""
    name = (reference.name or "").strip()
    if not name:
        return None
    if "." in name:
        name = name.rsplit(".", 1)[-1]
    name = name.strip()
    return name or None


def _receiver_basename(reference: SymbolReference) -> str | None:
    """Best-effort receiver token before the final method (e.g. params.append → params)."""
    expression = (reference.expression or reference.name or "").strip()
    if not expression:
        return None
    # Strip call args: params.append(x) → params.append
    head = expression.split("(", 1)[0].strip()
    if "." not in head:
        return None
    receiver = head.rsplit(".", 1)[0].strip()
    # Keep the last attribute segment of a chain: self.params.append → params
    if "." in receiver:
        receiver = receiver.rsplit(".", 1)[-1]
    receiver = receiver.strip()
    if not receiver or not re_match_ident(receiver):
        return None
    return receiver.lower()


def re_match_ident(value: str) -> bool:
    if not value:
        return False
    return value[0].isalpha() or value[0] == "_"


_BUILTIN_FREE_FUNCTIONS = frozenset(
    {
        "len",
        "str",
        "int",
        "float",
        "bool",
        "list",
        "dict",
        "set",
        "tuple",
        "sorted",
        "reversed",
        "enumerate",
        "zip",
        "map",
        "filter",
        "any",
        "all",
        "sum",
        "min",
        "max",
        "range",
        "isinstance",
        "issubclass",
        "hasattr",
        "getattr",
        "setattr",
        "callable",
        "iter",
        "next",
        "repr",
        "format",
        "print",
        "open",
        "type",
        "id",
        "hash",
        "abs",
        "round",
        "hex",
        "oct",
        "bin",
        "ord",
        "chr",
        "ascii",
        "divmod",
        "pow",
        "vars",
        "dir",
        "super",
        "property",
        "staticmethod",
        "classmethod",
        "object",
    }
)
_STRING_LIKE_METHODS = frozenset(
    {
        "join",
        "split",
        "rsplit",
        "splitlines",
        "strip",
        "lstrip",
        "rstrip",
        "replace",
        "startswith",
        "endswith",
        "find",
        "rfind",
        "index",
        "rindex",
        "count",
        "lower",
        "upper",
        "title",
        "capitalize",
        "casefold",
        "encode",
        "decode",
        "format",
        "format_map",
        "isalnum",
        "isalpha",
        "isdigit",
        "islower",
        "isupper",
        "isspace",
        "isnumeric",
        "partition",
        "rpartition",
        "zfill",
        "center",
        "ljust",
        "rjust",
        "translate",
        "maketrans",
    }
)
# datetime / date / timedelta methods — never internal repository symbols.
_DATETIME_LIKE_METHODS = frozenset(
    {
        "isoformat",
        "fromisoformat",
        "fromtimestamp",
        "utcfromtimestamp",
        "today",
        "utcnow",
        "now",
        "utcnow",
        "timestamp",
        "weekday",
        "isoweekday",
        "date",
        "time",
        "timetuple",
        "astimezone",
        "strftime",
        "strptime",
        "total_seconds",
        "replace",
    }
)
_DATETIME_RECEIVER_TOKENS = frozenset(
    {
        "date",
        "datetime",
        "time",
        "timedelta",
        "tz",
        "timezone",
        "due",
        "due_date",
        "borrow_date",
        "borrowed_on",
        "return_date",
        "returned_on",
        "created_at",
        "updated_at",
        "expires",
        "expiry",
        "start",
        "end",
        "when",
        "stamp",
        "ts",
    }
)


def _external_stdlib_alias_label(reference: SymbolReference) -> str | None:
    """Remap bare stdlib type aliases / modules that are not internal symbols."""
    if reference.target_symbol_id or reference.target_module_id:
        return None
    name = (reference.name or "").strip()
    if not name:
        return None
    # Attribute forms already handled by builtin remapping when they are calls.
    bare = name.split(".", 1)[0]
    stdlib_names = getattr(__import__("sys"), "stdlib_module_names", None)
    known = frozenset(stdlib_names) if stdlib_names else frozenset({"sqlite3", "re", "json"})
    aliases = frozenset(
        {
            "date",
            "time",
            "datetime",
            "timedelta",
            "timezone",
            "tzinfo",
            "path",
            "purepath",
        }
    )
    lowered = bare.lower()
    if lowered in {item.lower() for item in aliases} or bare in known:
        return f"stdlib:{bare}"
    return None


def _external_builtin_container_label(reference: SymbolReference) -> str | None:
    """Return external:builtin:* when unresolved call looks like a builtin/stdlib API."""
    if reference.kind != SymbolReferenceKind.CALL:
        return None
    if reference.call_kind not in {
        CallKind.METHOD_CALL,
        CallKind.UNKNOWN_CALL,
        CallKind.FUNCTION_CALL,
    }:
        return None
    if reference.target_symbol_id or reference.target_module_id:
        return None
    method = _call_method_basename(reference)
    if method is None:
        return None
    expression = (reference.expression or reference.name or "").lower()
    name = (reference.name or "").lower()

    # Bare builtin free functions (len(...), sorted(...)) — never internal deps.
    if (
        "." not in name
        and "." not in expression
        and method in _BUILTIN_FREE_FUNCTIONS
    ):
        return f"external:builtin:{method}"

    # Require an attribute call shape (receiver.method) for method remapping.
    if "." not in name and "." not in expression:
        return None
    receiver = _receiver_basename(reference)
    if receiver is None:
        return None

    if method in _STRING_LIKE_METHODS:
        if (
            receiver in _CONTAINER_RECEIVER_TOKENS
            or any(
                token in receiver
                for token in (
                    "str",
                    "text",
                    "name",
                    "path",
                    "msg",
                    "message",
                    "label",
                    "key",
                    "value",
                    "line",
                    "body",
                    "content",
                    "sql",
                    "query",
                    "token",
                )
            )
            or receiver.endswith(
                ("_str", "_text", "_name", "_path", "_msg", "_key", "_sql")
            )
        ):
            return f"external:builtin:{method}"

    if method in _DATETIME_LIKE_METHODS:
        if (
            receiver in _DATETIME_RECEIVER_TOKENS
            or any(token in receiver for token in ("date", "time", "due", "expir", "stamp"))
            or receiver.endswith(("_at", "_on", "_date", "_time", "_ts"))
        ):
            return f"external:builtin:{method}"
        # Class-level helpers: date.today(), datetime.now()
        if receiver in {"date", "datetime", "time", "timezone"}:
            return f"external:builtin:{method}"

    list_like = method in _CONTAINER_LIST_METHODS
    dict_like = method in _CONTAINER_DICT_METHODS
    set_like = method in _CONTAINER_SET_METHODS
    if not (
        list_like
        or dict_like
        or set_like
        or method in _STRING_LIKE_METHODS
        or method in _DATETIME_LIKE_METHODS
    ):
        return None

    # Strong list mutators with plural/container receivers (params.append, clauses.extend).
    if method in {"append", "extend", "insert"} and (
        receiver in _CONTAINER_RECEIVER_TOKENS
        or receiver.endswith("s")
        or receiver.endswith("_list")
        or receiver.endswith("_items")
    ):
        return f"external:builtin:{method}"

    # Dict/map-style accessors need receiver evidence; do not suppress arbitrary .get/.pop.
    if method in {"get", "setdefault", "popitem", "keys", "values", "items"}:
        if receiver in _CONTAINER_RECEIVER_TOKENS or any(
            token in receiver
            for token in ("dict", "map", "param", "option", "config", "cache", "kwargs")
        ):
            return f"external:builtin:{method}"
        return None

    if method == "pop":
        if receiver in _CONTAINER_RECEIVER_TOKENS or receiver.endswith("s"):
            return f"external:builtin:{method}"
        return None

    if receiver in _CONTAINER_RECEIVER_TOKENS:
        return f"external:builtin:{method}"
    return None


def _external_dbapi_label(reference: SymbolReference) -> str | None:
    """Return external:dbapi:* label when this looks like a DB-API method call."""
    if reference.kind != SymbolReferenceKind.CALL:
        return None
    if reference.call_kind not in {
        CallKind.METHOD_CALL,
        CallKind.UNKNOWN_CALL,
    }:
        return None
    # Only when the callee is not resolved to a repository symbol/module.
    if reference.target_symbol_id or reference.target_module_id:
        return None
    method = _call_method_basename(reference)
    if method is None:
        return None
    expression = (reference.expression or reference.name or "").lower()
    # Basename-only unresolved Name() calls are not treated as DB-API.
    if (
        reference.call_kind != CallKind.METHOD_CALL
        and "." not in (reference.name or "")
        and "(" not in expression
    ):
        return None
    if method in _DB_API_CORE_METHODS:
        return f"external:dbapi:{method}"
    if method in _DB_API_CONTEXTUAL_METHODS:
        if any(token in expression for token in _DB_API_CONTEXT_TOKENS):
            return f"external:dbapi:{method}"
    return None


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

        # Ordinary DB-API / container builtin methods on unresolved receivers are
        # external runtime APIs, not missing internal repository symbols.
        if target_id is None:
            external_label = _external_dbapi_label(reference)
            external_kind = "dbapi"
            if external_label is None:
                external_label = _external_builtin_container_label(reference)
                external_kind = "builtin"
            if external_label is None:
                external_label = _external_stdlib_alias_label(reference)
                if external_label is not None:
                    external_kind = "stdlib_alias"
            if external_label is not None:
                unresolved_label = external_label
                resolution = GraphEdgeResolutionStatus.UNRESOLVED
                confidence = ImpactConfidence.MEDIUM
                method_name = _call_method_basename(reference) or "call"
                if external_kind == "dbapi":
                    explanation = (
                        f"Database API method '{method_name}' "
                        "(PEP 249-style); not treated as an unresolved internal "
                        "repository dependency"
                    )
                elif external_kind == "stdlib_alias":
                    explanation = (
                        f"Standard-library name or object method '{reference.name}' "
                        "is not treated as an unresolved internal repository dependency"
                    )
                else:
                    explanation = (
                        f"Built-in/container method '{method_name}' on a "
                        "list/dict/set-like receiver; not treated as an unresolved "
                        "internal repository dependency"
                    )
                evidence = GraphEdgeEvidence(
                    source_file_path=evidence.source_file_path,
                    start_line=evidence.start_line,
                    start_col=evidence.start_col,
                    end_line=evidence.end_line,
                    end_col=evidence.end_col,
                    expression=evidence.expression,
                    explanation=explanation,
                    method=evidence.method,
                )

        # Unresolved bare NAME loads without a module/symbol target are local
        # bindings (parameters, assigned locals), not missing internal imports.
        # Do not materialize them as dependency-graph edges.
        if (
            target_id is None
            and reference.kind == SymbolReferenceKind.NAME
            and reference.call_kind == CallKind.NOT_A_CALL
            and not reference.target_module_id
            and not reference.target_symbol_id
            and unresolved_label is not None
            and not str(unresolved_label).startswith(("stdlib:", "external:"))
        ):
            continue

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
