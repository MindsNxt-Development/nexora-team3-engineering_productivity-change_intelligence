# Change Intelligence Phase 3 — Mapping Review and Resolution

## Scope

Phase 3 adds a controlled mapping-review workflow for unresolved, ambiguous, and conflicting Change Intelligence associations. Reviewers can inspect source references and candidates, confirm or reject candidates, correct an association, reopen a reviewed mapping, and retrieve an auditable decision history.

Phase 3 does **not**:

- Call an LLM
- Perform scope, code, dependency, or risk analysis
- Mutate Team 1 / Team 2 / GitHub provider source records
- Write to Engineering Productivity SQLite models, Alembic migrations, or credential files
- Introduce durable database persistence

## Review lifecycle and status definitions

| Status | Meaning |
| --- | --- |
| `confirmed_automatically` | Source providers already agree on a resolved association. Visible when listing with `include_automatic=true`. Not rewritten by confirm/reject/correct. |
| `pending_review` | Association needs human review (for example ambiguous or unavailable source evidence). |
| `conflict_requiring_review` | Conflicting source references require human resolution. |
| `unresolved` | No usable candidates are available yet. |
| `confirmed_by_reviewer` | A development/test reviewer confirmed or corrected a candidate. Stored as an override, not as source mutation. |
| `rejected_by_reviewer` | A development/test reviewer rejected the available candidates/association. |

Decision actions: `system_seed`, `confirm`, `reject`, `correct`, `reopen`.

Supported relationship types:

- `pull_request_task`
- `pull_request_project`
- `pull_request_repository`
- `commit_task`
- `employee_task_assignment`

Automatic confirmed associations are distinguished from human-reviewed associations through `status`, `automatic_confirmed`, and the presence/absence of `current_override`.

## Reviewer identity limitation

Product authentication is not available. Review requests must include an explicit development/test reviewer:

```json
{
  "reviewer": {
    "reviewer_id": "dev:reviewer:example",
    "display_name": "Example Reviewer",
    "authenticity": "development_test"
  }
}
```

`authenticity` must be `development_test`. No reviewer identities are fabricated by the service. Health reports `reviewer_auth: development_test_only`.

## Storage decision

No durable CI-only storage abstraction existed before Phase 3.

**Implemented now:** `InMemoryMappingReviewStore` under `app/change_intelligence/storage/`.

Limitations:

- Process-local memory only
- Lost on process restart
- Not shared across workers
- Suitable for development and automated tests only

**Phase 3.1 status:** Durable PostgreSQL persistence is implemented. See
[`CHANGE_INTELLIGENCE_PHASE3_1.md`](CHANGE_INTELLIGENCE_PHASE3_1.md).

The in-memory store remains available for isolated unit tests. Production must use
PostgreSQL (`CI_DATABASE_URL` + `CI_MAPPING_STORE_BACKEND=postgresql|auto`).

## API contracts

All routes remain under `/api/v1/change-intelligence`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/mapping-reviews` | List review items. Filters: `status`, `relationship_type`, `include_automatic`. |
| GET | `/mapping-reviews/{mapping_id}` | Retrieve one mapping plus history. |
| GET | `/mapping-reviews/{mapping_id}/history` | Retrieve decision history only. |
| POST | `/mapping-reviews/{mapping_id}/confirm` | Confirm a candidate. |
| POST | `/mapping-reviews/{mapping_id}/reject` | Reject candidates/association. |
| POST | `/mapping-reviews/{mapping_id}/correct` | Correct to a concrete target. |
| POST | `/mapping-reviews/{mapping_id}/reopen` | Reopen a previously reviewed mapping. |

Existing Phase 1/2 endpoints are unchanged and remain backward-compatible. Context assembly still returns provider-derived associations; human overrides are stored through the mapping-review API and do not silently rewrite source context fields. Phase 3.2 projects those decisions into additive `mapping_projections` on the analysis context — see [`CHANGE_INTELLIGENCE_PHASE3_2.md`](CHANGE_INTELLIGENCE_PHASE3_2.md). Phase 3.3 adds the Mapping Review UI — see [`CHANGE_INTELLIGENCE_PHASE3_3.md`](CHANGE_INTELLIGENCE_PHASE3_3.md). Phase 4 consumes usable projections for deterministic task/code analysis — see [`CHANGE_INTELLIGENCE_PHASE4.md`](CHANGE_INTELLIGENCE_PHASE4.md).

Error codes:

- `404` `ci_mapping_not_found`
- `409` `ci_mapping_automatic`, `ci_mapping_already_reviewed`, `ci_mapping_not_reviewed`, `ci_mapping_not_reviewable`
- `422` `ci_mapping_unknown_candidate`, `ci_mapping_invalid_candidate`, `ci_mapping_candidate_mismatch`, `ci_mapping_invalid_correction`, `ci_reviewer_*`

## Audit history

Each decision history entry preserves:

- Original association snapshot
- Previous and new decision/status
- Previous and new override (when present)
- Reviewer identity (for human actions)
- Decision timestamp
- Rationale
- Source identifiers
- Source fingerprint
- Reopen reason when applicable

Source fingerprints detect when provider evidence changes after a human review. The reviewed status is preserved until a reviewer reopens the mapping.

## Prevention of silent source overwrites

- Overrides are stored only in the CI mapping-review store.
- Refresh updates source snapshots and candidates for open/automatic items.
- For human-reviewed items, refresh may set `source_changed_since_review` but does not clear the override or invent a new source record.
- Confirm/reject/correct never call provider write APIs (none exist) and never edit EP persistence.

## Health

`GET /change-intelligence/health` reports:

- `phase: 3`
- `persistence: in_memory_dev`
- `durable_persistence: disabled`
- `mapping_review: enabled`
- `reviewer_auth: development_test_only`
- `analysis: not_started`
