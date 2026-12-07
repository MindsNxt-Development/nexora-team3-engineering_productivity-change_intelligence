# Change Intelligence Phase 3.2 — Mapping Decision Projection

## Scope

Phase 3.2 projects persisted human-reviewed mapping decisions into the normalized
`AnalysisContext` so downstream analysis can see a trustworthy effective view of
relationships without mutating provider evidence.

Phase 3.2 does **not**:

- Implement task-scope, code, dependency, impact, risk, or readiness analysis
- Add LLM calls, caching, or background workers
- Mutate Team 1 / Team 2 / GitHub provider source records
- Write review decisions as a side effect of context assembly
- Change Engineering Productivity SQLite models, migrations, or APIs
- Add mapping-review UI (Phase 3.3)

## Projection architecture

```
providers → Phase 2 context assembly
                ↓
        AnalysisContext (source + automatic fields unchanged)
                ↓
   MappingProjectionService (read-only)
                ↓
     load persisted MappingReviewRecord(s) by mapping_id
                ↓
     validate fingerprint / source_changed_since_review
                ↓
     project effective relationship + provenance
                ↓
   AnalysisContext.mapping_projections (additive)
```

Execution flow inside `ChangeIntelligenceService.get_context`:

1. Assemble the Phase 1/2 normalized context as before.
2. Read matching mapping-review records from the configured Phase 3.1 store
   (memory or PostgreSQL). No `refresh_from_sources` call.
3. `MappingProjectionService.project(context, reviews)` merges automatic
   context-derived mappings with persisted decisions.
4. Return the same context object with additive `mapping_projections`.

The projection layer never issues provider calls and never writes to the store.

## Evidence layers

| Layer | Meaning |
| --- | --- |
| `source_evidence` | Snapshot of what providers / automatic association supplied |
| `automatic_resolution_*` | What Phase 2 normalization resolved from current context |
| `review_decision` | Latest human decision summary (identity, rationale, override, timestamps) |
| `effective` | Relationship downstream analysis may use when `effective_availability=available` |

Original provider-backed fields on `AnalysisContext` (`task_association`,
relationship lists, commits, employees, etc.) are never overwritten by projection.

## Decision-status behaviour

| Status | Effective behaviour |
| --- | --- |
| `confirmed_automatically` | Effective relationship from automatic target; provenance `automatic_resolution` |
| `pending_review` | No effective confirmed relationship (`unavailable_pending_review`) |
| `conflict_requiring_review` | No effective relationship (`unavailable_conflict`) |
| `unresolved` | No effective relationship (`unavailable_unresolved`) |
| `confirmed_by_reviewer` | Effective from current override when fingerprint is valid; provenance `review_decision` |
| `rejected_by_reviewer` | No effective relationship (`unavailable_rejected`); no silent fallback to rejected automatic candidate |
| Reopened (→ pending/conflict/unresolved) | Previous confirmation is no longer effective; history remains on the review record |
| Human-reviewed + `source_changed_since_review` | `unavailable_stale_review`; override preserved in `review_decision` but not applied as effective |

## Fingerprint validation

Phase 3 stores `source_fingerprint` and sets `source_changed_since_review` when
refresh detects changed provider evidence for a human-reviewed mapping.

Projection trusts that flag:

- Valid fingerprint → apply confirm/reject/correct semantics.
- Stale fingerprint → expose `unavailable_stale_review` and require the existing
  reopen/review workflow. History and override remain intact.

Projection does not clear overrides or rewrite history.

## Supported relationship types

Same set as Phase 3:

- `pull_request_task` (`pr_task:{repo}:{number}`)
- `pull_request_project` (`pr_project:{repo}:{number}`)
- `pull_request_repository` (`pr_repository:{repo}:{number}`)
- `commit_task` (`commit_task:{repo}:{number}:{sha}`)
- `employee_task_assignment` (`employee_task:…` / `employee_task_conflict:…`)

Derived relationships (project, commit→task) stay consistent with the PR→task
evidence they inherit. Multiple mappings for one PR are returned as separate
projection entries and do not overwrite each other.

Missing persisted review records fall back to automatic/unresolved behaviour from
the current context snapshot.

## API response additions

Existing routes and fields remain backward compatible.

Additive on `GET /change-intelligence/contexts/{repository_id}/pull-requests/{number}`
(and any response that returns `AnalysisContext`):

- `mapping_projections: ProjectedMappingRelationship[]`

Each projection includes `mapping_id`, `relationship_type`, `subject`,
`source_evidence`, automatic fields, optional `review_decision`, optional
`effective`, `effective_availability`, and `explanation`.

Health reports `phase: 3.2` and `mapping_projection: enabled`.

## Test coverage

- Unit: status semantics, fingerprint stale/valid, corrections, reopen,
  relationship types, multi-mapping isolation, missing reviews, provider evidence
  unchanged, history intact.
- Integration (PostgreSQL): projection over durable store; DB unavailability keeps
  existing clear failure behaviour; Phase 3 review API regression.

## Known limitations

- Context assembly does not auto-seed the review store; reviews appear only after
  mapping-review refresh/decision APIs have persisted them.
- Project candidates for unresolved PR→task cases may be empty in pure context
  projection until a persisted review (with provider-enriched candidates) exists.
- No Phase 4 analysis consumes `effective` yet; this phase only exposes the view.
- No mapping-review UI (Phase 3.3).
