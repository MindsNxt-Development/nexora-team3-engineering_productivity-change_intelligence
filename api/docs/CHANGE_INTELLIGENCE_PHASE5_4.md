# Change Intelligence Phase 5.4 — Repository Impact Analysis & Task/PR Scope Comparison

## 1. Purpose and scope

Phase 5.4 compares base and head revisions, walks the Phase 5.3 dependency graph
for direct and transitive impact, and optionally compares PR changes against
task requirements using Phase 3.2 mapping projection and Phase 4 analysis.

This phase does **not** implement:

- Risk scores or low/medium/high impact severity
- Deployment readiness / merge decisions
- Production intelligence, RCA, AI fixes, or test recommendations
- Public API or UI endpoints for impact
- Persistence of impact results
- Live GitHub integration or LLM analysis

Repository impact works even when task mapping is unavailable or ambiguous.
Scope results are independent of impact findings.

## 2. Architecture and data flow

```text
base revision ──► DependencyExtractionService.extract ──► base symbols/modules
head revision ──► DependencyExtractionService.extract ──► head symbols + graph
                         │
                         ▼
              detect_base_head_changes (5.4.1)
                         │
                         ▼
              analyze_impact reverse BFS (5.4.2–5.4.4)
                         │
                         ▼
              optional Phase 4 scope (5.4.5)
                         │
                         ▼
              UnifiedImpactAnalysisResult (5.4.6)
```

Orchestrator: `RepositoryImpactService`
(`app/change_intelligence/analysis/impact_service.py`).

DI: `get_repository_impact_service` — **no public HTTP route**.

## 3. Change detection (5.4.1)

Compares inventory/snapshot availability and content between base and head:

| File kind | Meaning |
| --- | --- |
| `added` | Present only on head (analyzable) |
| `modified` | Present on both; content differs |
| `deleted` | Present only on base (analyzable) |
| `unchanged` | Same available content |
| `comparison_unavailable` | missing / truncated / binary / unsupported |

Symbols are matched by revision-agnostic key
`(module_id|qualname|kind)`. Added / modified / deleted symbols carry
`ChangedSymbol` evidence with revision identity preserved on symbol ids.

## 4. Direct and transitive impact (5.4.2–5.4.3)

- Dependency direction: if A depends on B, graph edge is A → B.
- Impact walks the **reverse** graph from changed seeds.
- Depth 0: changed components on the head graph.
- Depth 1: **direct** dependents.
- Depth ≥ 2: **indirect** (transitive) dependents.
- Cycles and duplicate paths: BFS with shortest-depth wins; no hang.
- Configurable `TraversalLimits` (`max_depth`, `max_nodes`).
- Unresolved / ambiguous edges are recorded as notes and **not** traversed as
  invented relationships.

## 5. Findings (5.4.4)

Each `ImpactFinding` includes:

- Affected path / optional symbol
- `impact_effect`: `direct` | `indirect`
- `relationship_kind`, confidence, resolution status
- Dependency path hops (when depth ≥ 1)
- Evidence references and source locations
- Per-finding limitations when relevant

No severity or risk score fields.

## 6. Task/PR scope (5.4.5)

Reuses `ChangeAnalysisService` / Phase 4 classifications:

- `in_scope`, `out_of_scope`, `partially_in_scope`, `uncertain`
- Respects missing, stale, rejected, reopened, conflicting, and ambiguous
  mappings (`EffectiveAvailability`)
- Never guesses task associations from filenames
- Skips cleanly when no PR number or no usable mapping — impact still runs

## 7. Unified result (5.4.6)

`UnifiedImpactAnalysisResult` (`schema_version="5.4"`) contains:

1. `change_summary` — base/head file and symbol deltas
2. `findings` / `impact` — repository impact envelope
3. `scope` — task/PR scope section when requested
4. `unresolved_dependencies` + `coverage`
5. Aggregate `limitations`

## 8. Compatibility

- Phase 5.1–5.3 extraction, graphs, and schemas remain unchanged in behavior.
- Additive fields on `ImpactFinding` / `ImpactRelationshipKind` /
  `ChangedSymbolBasis` are optional for older consumers.
- EP isolation preserved; no EP model/migration/contract changes.

## 9. Phase 5.4.1 hardening

- Deleted modules/symbols emit depth-0 findings with base-revision evidence.
- Base-graph reverse dependents of deleted modules are mapped to head by
  path/`module_id` (node ids are never mixed across revisions).
- Head unresolved edges that still reference deleted internals become
  `unresolved_dependency` findings (stdlib/external prefixes never match).
- Content-identical add/delete pairs annotate `possible_rename_peer` without
  collapsing change kinds.
- Reverse adjacency and seed queues are sorted for deterministic traversal.
- Unresolved/ambiguous/external/stdlib notes are summarized in coverage
  limitations (not treated as unaffected).

## 10. Known boundaries / next opportunities

Deferred (require approval): public impact API/UI, persistence, live GitHub
snapshot adapter, blast-radius visualizations.

Risk architecture schemas (Phase 5.5.1): [`CHANGE_INTELLIGENCE_PHASE5_5_1.md`](CHANGE_INTELLIGENCE_PHASE5_5_1.md).
Evaluators remain deferred.
