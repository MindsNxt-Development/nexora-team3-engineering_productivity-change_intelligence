# Change Intelligence Phase 5.3.6 — Dependency Graph Construction

## Scope

Build a deterministic directed dependency graph from modules, symbols, resolved
imports, and symbol references/calls. No traversal, impact analysis, API, UI,
persistence, or live GitHub.

## Schemas

`schemas/dependency_graph.py`:

- `GraphNode` — module / package / class / function / method / other_symbol
- `GraphEdge` — typed directed edge with resolution, confidence, evidence
- `GraphEdgeEvidence` — source location + expression
- `UnresolvedGraphObservation` — when no stable source node exists
- `DependencyGraph` — nodes, edges, observations, counts, limitations

`DependencyExtractionResult.dependency_graph` is additive optional.

## Node identity

| Kind | ID |
| --- | --- |
| Module/package | `node:module:{revision}:{module_id}` |
| Symbol | `node:symbol:{symbol_id}` |

## Edge types

- `module_import`
- `symbol_reference`
- `function_call`
- `method_call`
- `class_instantiation`

## Deduplication

Equivalent edges share `edge_id` derived from
`(edge_type, source_node_id, target_node_id, unresolved_label)`.
Additional source locations append to `evidence` (unique by location/expression).

## Cycles

Cycles are retained as ordinary directed edges. No cycle detection failure.

## Unresolved / ambiguous

No invented target nodes. Stdlib/external/unresolved/ambiguous imports become
edges with `target_node_id=None` and an `unresolved_label`. Unresolved calls /
references follow the same rule.

## Integration

`DependencyExtractionService` calls `build_dependency_graph` after reference
extraction. Fingerprint includes node/edge ids.

Phase 5.3 overview: [`CHANGE_INTELLIGENCE_PHASE5_3.md`](CHANGE_INTELLIGENCE_PHASE5_3.md).
