# Change Intelligence Phase 3.3 — Mapping Review UI

## Scope

Phase 3.3 adds a Mapping Review screen to the existing Nexora React application so reviewers can inspect evidence, resolve open mappings, and audit decisions using the Phase 3 APIs and Phase 3.1 persistence.

Phase 3.3 does **not**:

- Change mapping decision semantics, fingerprints, or PostgreSQL persistence
- Call providers or LLMs from the frontend
- Implement Phase 4 analysis
- Redesign Engineering Productivity pages

## Page and component structure

Feature root: `ui/src/features/change-intelligence/`

| Module | Role |
| --- | --- |
| `MappingReviewPage.tsx` | Overview counts, filters, list, detail orchestration |
| `MappingReviewDetail.tsx` | Evidence layers, effective relationship summary, detail shell |
| `MappingReviewActions.tsx` | Confirm / reject / correct / reopen forms |
| `MappingReviewHistory.tsx` | Chronological audit history |
| `mappingReviewUtils.ts` | Labels, action eligibility, client filters, counts |
| `MappingReviewPage.test.tsx` | Vitest / Testing Library coverage |

Supporting:

- `ui/src/types/changeIntelligence.ts` — API contracts
- `ui/src/services/changeIntelligenceApi.ts` — `apiRequest` wrappers

Styles live under the existing `ui/src/styles/global.css` (`.ci-*` classes).

## Navigation integration

- Route: `/change-intelligence/mapping-reviews` in `ui/src/App.tsx` (inside `AppShell`)
- Sidebar item: **Mapping Review** in `ui/src/components/layout/AppShell.tsx`

EP routes and pages are unchanged aside from the additive nav entry.

## API endpoints and payloads

Base prefix: `/api/v1/change-intelligence`

| Method | Path | UI use |
| --- | --- | --- |
| GET | `/mapping-reviews` | List + overview (`status`, `relationship_type`, `include_automatic`) |
| GET | `/mapping-reviews/{mapping_id}` | Detail + embedded history |
| GET | `/mapping-reviews/{mapping_id}/history` | Available; detail primarily uses get-mapping history |
| POST | `/mapping-reviews/{mapping_id}/confirm` | Confirm candidate |
| POST | `/mapping-reviews/{mapping_id}/reject` | Reject mapping |
| POST | `/mapping-reviews/{mapping_id}/correct` | Correct target |
| POST | `/mapping-reviews/{mapping_id}/reopen` | Reopen reviewed mapping |

Decision posts send:

- `reviewer` with `authenticity: "development_test"`
- `rationale` (required)
- `expected_version` from the current item
- `idempotency_key` generated per submit attempt

Overview counts are derived from a full list with `include_automatic=true` (including stale via `source_changed_since_review`). Text search is client-side over the filtered list.

## Reviewer identity limitations

Product authentication is not available. The UI uses the Phase 3 `development_test` reviewer contract and shows an explicit banner that this is not production auth. Reviewer ID and display name are editable; authenticity is fixed to `development_test`.

## Supported actions and workflow constraints

| Action | When enabled |
| --- | --- |
| Confirm | Open statuses with at least one concrete candidate |
| Reject | Open statuses (`pending_review`, `conflict_requiring_review`, `unresolved`) |
| Correct | Open or human-reviewed statuses (backend allows both) |
| Reopen | `confirmed_by_reviewer` or `rejected_by_reviewer` |

Automatically confirmed mappings are hidden by default (`include_automatic=false`) and do not expose confirm/reject. The UI does not invent actions the backend would reject; backend validation remains authoritative.

Evidence presentation distinguishes:

1. Original provider evidence
2. Automatic resolution / candidates
3. Current human review decision
4. Effective relationship used by analysis (with stale/awaiting caveats)

## Test coverage

`MappingReviewPage.test.tsx` covers page render, loading, empty, error/retry, list, status and relationship filters, text filter, detail/evidence/history, stale display, confirm/reject/correct/reopen, rationale validation, duplicate-submit prevention, action API failure, and nav integration.

## Known limitations

- Development reviewer identity only — not product SSO/RBAC
- Mapping ID / repository text filter is client-side on the current list page
- Phase 3.2 `mapping_projections` on analysis context are not separately edited here; review APIs remain the write path
- No Phase 4 analysis UI
