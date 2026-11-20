# Phase 7.8 — Operator SQLite Analytics Cutover Runbook

**Status:** Controlled enablement support only. Do **not** enable SQLite for real
repositories without explicit approval.

**Defaults (must remain until approval):**

- `ANALYTICS_READ_FROM_SQLITE=false`
- `ANALYTICS_SQLITE_REPOSITORY_ALLOWLIST=` (empty)
- `ANALYTICS_SQLITE_ORGANISATION_ALLOWLIST=` (empty)
- `ANALYTICS_SQLITE_PARITY_COMPARE=false` (unused; do not rely on it)

---

## 1. Select rollout repositories

1. Choose a small allowlist of `owner/repo` identities (preferred) and/or organisation logins.
2. Confirm each repository appears in the persisted catalogue (live catalogue refresh with `catalogue_persist_enabled=true`, or prior sync).
3. Confirm a PAT connection mapping exists for future manual sync.
4. For DORA families, confirm verified workflow registry entries exist.

---

## 2. Required manual syncs (never automatic)

For each selected repository (or org filter), run:

```http
POST /api/v1/sync/workflow-runs?mode=auto&repository=owner/repo
POST /api/v1/sync/pull-requests?mode=auto&repository=owner/repo
POST /api/v1/sync/lead-time-commits?mode=auto&repository=owner/repo
```

Modes: `auto` | `initial` | `incremental`.

Do **not** trigger sync from analytics endpoints, dashboards, or filter changes.

---

## 3. Inspect sync job results

From each sync response, verify per-repository:

- `completeness` is `complete` (not `partial` / `failed`)
- `watermark_advanced` as expected for the reporting window
- notes do not indicate truncation that invalidates the intended metrics

Entity types:

| Sync | Entities |
|------|----------|
| workflow-runs | `workflow_runs` |
| pull-requests | `pull_requests`, `pull_request_reviews`, `pull_request_files`, `pull_request_timeline_events` |
| lead-time-commits | `commit_snapshots` (+ compare pairs in checkpoint cursor), `commit_pull_requests` |

There is no separate GET for raw `SyncEntityStatus` / `SyncCheckpoint` rows; use sync job results plus the readiness helper in code/tests.

---

## 4. Validate readiness (code helper)

Use `AnalyticsCutoverReadinessService.assess_repository(owner, repo, metric_families=[...])`.

- Incomplete required entities → **not ready** (do not invent success).
- Empty-but-complete sync → ready for that family (distinguish from missing sync).
- Staleness: only enforced when `ANALYTICS_SQLITE_MAX_STALENESS_HOURS` is set.  
  **Proposed policy for review:** 72 hours (`PROPOSED_MAX_STALENESS_HOURS`).

---

## 5. Parity validation

Use the Phase 7.7 harness (`analytics_parity_harness`) against the **same** repository scope and reporting period as the intended cutover.

Record:

- Confirmed numeric/completeness matches
- Approved class G differences (live pagination caps, request counters)
- Class C blockers (missing sync) — re-sync before enablement

---

## 6. Enable SQLite (after approval only)

Example scoped enablement (environment / `api/.env`):

```env
ANALYTICS_READ_FROM_SQLITE=true
ANALYTICS_SQLITE_REPOSITORY_ALLOWLIST=acme/widgets,acme/gadgets
ANALYTICS_SQLITE_ORGANISATION_ALLOWLIST=
# optional:
# ANALYTICS_SQLITE_MAX_STALENESS_HOURS=72
```

Restart the API process so settings reload.

Unlisted repositories continue on live GitHub. Selected repositories use SQLite for migrated metrics with **no silent GitHub fallback**.

---

## 7. Rollback (non-destructive)

```env
ANALYTICS_READ_FROM_SQLITE=false
# optionally clear allowlists
ANALYTICS_SQLITE_REPOSITORY_ALLOWLIST=
ANALYTICS_SQLITE_ORGANISATION_ALLOWLIST=
```

Restart the API. Live GitHub analytics resume. SQLite history, sync checkpoints, and encrypted PATs are **preserved**.

---

## 8. SQLite operational notes

- Default DB file: `api/data/nexora.db` (`DATABASE_FILE_PATH`)
- WAL enabled on connect; fine for multi-threaded single process
- Multi-process / multi-host SQLite file sharing is **not** recommended without an explicit ops plan
- Backup: copy `nexora.db` (+ `-wal`/`-shm` if present) during a quiet window
- Schema changes: Alembic only (not at analytics startup)
