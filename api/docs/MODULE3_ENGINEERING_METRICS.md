# Module 3 — Engineering Metrics (Consolidated Reference)

Phase-specific docs remain authoritative for implementation history:

- `MODULE3_PHASE3A_DEPLOYMENT_INTEGRATION.md`
- `MODULE3_PHASE3B_DORA_METRICS.md`
- `MODULE3_PHASE3C_DEPLOYMENT_FAILURE_RECOVERY.md`
- `MODULE3_PHASE3D_CODE_CHURN_FILE_REVISIT.md`

This document is the consolidated technical reference for Module 3.

---

## 1. Purpose and scope

Module 3 surfaces **live-fetched** engineering metrics from GitHub for ICP repositories:

| Metric | Kind |
|---|---|
| Production Deployment Frequency | Actions production success runs |
| Lead Time for Changes | Commit → production deploy |
| Production Deployment Failure Rate | **Operational proxy** (not incident DORA CFR) |
| Deployment Recovery Time | **Operational proxy** (not incident MTTR) |
| Code Churn | Merged PR additions + deletions |
| File Revisit Rate | Path repeat across merged PRs (not bug/rework proof) |

**Out of scope:** Team Insights, Engineering Intelligence, Change Intelligence, RCA, incident integrations, PostgreSQL persistence, ICP workflow changes.

---

## 2. Architecture

```
UI /engineering-metrics
  → GET .../engineering-metrics (+ optional GET .../deployments for history table)
    → EngineeringMetricsService
         ├─ DeploymentService.collect_deployment_events (allowlisted workflows)
         ├─ ChurnRevisitService.compute (merged PRs + files)
         └─ DF / LT / Failure / Recovery calculators
    → GitHubClient (single shared client; Fernet-encrypted PAT)
```

Key modules:

| Area | Path |
|---|---|
| Workflow allowlist | `app/core/deployment_workflows.py` |
| GitHub Actions / compare / PR APIs | `app/clients/github_client.py` |
| Normalization + history | `app/services/deployment_service.py` |
| DORA + proxies | `app/services/engineering_metrics_service.py` |
| Churn + revisit | `app/services/churn_revisit_service.py` |
| Schemas | `app/schemas/engineering_metrics.py`, `deployments.py` |
| Route | `GET /api/v1/analytics/repositories/{owner}/{repo}/engineering-metrics` |
| UI | `ui/src/features/engineering-metrics/` |

One `GitHubClient` instance per request path. No duplicate clients.

---

## 3. Data sources

- **Deployments:** GitHub Actions workflow runs for explicitly configured ICP workflows only (never inferred from CI/lint/test).
- **Lead time:** `compare` API between consecutive same-component production successes + optional commit→PR lookups.
- **Churn / revisit:** Closed PRs → PR detail (`additions`/`deletions`) → PR files (`filename`, `previous_filename`, `status`).

Live-fetch only; no local metric store.

---

## 4. Workflow mapping (ICP)

| Repository | Workflow | Environment | Component | Expected branch |
|---|---|---|---|---|
| `indiacollab/India-collaboration-frontend` | `deploy-frontend.yml` | development | frontend | `ICP-dev` |
| `indiacollab/India-collaboration-frontend` | `production-frontend.yml` | production | frontend | `main` |
| `indiacollab/india-collaboration-backend` | `deploy-backend.yml` | development | backend | `ICP-Dev` |
| `indiacollab/india-collaboration-backend` | `production-backend.yml` | production | backend | `main` |

Unconfigured repositories: deploy metrics unavailable; Code Churn / File Revisit still compute when the repo is accessible.

---

## 5. Metric definitions

### Production Deployment Frequency

```
value = count(successful production workflow runs in [from, to))
```

- Components counted separately (frontend + backend); totals are component events, not deduplicated product releases.
- Development / CI excluded.
- Same SHA, distinct runs → distinct events.
- Timestamp basis: `deployment_effective_at` = `completed_at → updated_at → run_started_at → created_at`.

### Lead Time for Changes

```
lead_time_hours = deploy_effective_at − commit_author_date
value / median / mean over eligible newly introduced commits
```

- Previous same-component production success is the baseline SHA.
- Incomplete compares → `sample_complete=false`.
- Negative lead times excluded (not flipped).

### Production Deployment Failure Rate (proxy)

```
rate (%) = failures / (successes + failures) × 100
```

- Cancelled / timed_out / neutral excluded from denominator.
- Labelled `metric_kind=operational_proxy` — **not** incident-based DORA CFR.

### Deployment Recovery Time (proxy)

```
recovery_hours = effective_at(next same-component success) − effective_at(failure)
value = median(matched); mean also reported
```

- Unmatched failures remain unmatched (`recovery_hours=null`).
- Shared recovery successes flagged (`shared_recovery_success`).
- **Not** incident MTTR.

### Code Churn

```
PR Churn = additions + deletions
Total = Σ PR Churn over eligible merged PRs in [from, to)
```

- PR-level totals only (file totals never added again).
- Missing size → unavailable aggregate (not zero).

### File Revisit Rate

```
rate (%) = unique_revisited / unique_touched × 100
```

- 30-day window (configurable); lookback `from − 30d`.
- Distinct merged PRs; file counted once in numerator.
- Renames joined via `previous_filename`.
- **Not** a bug rate or definitive rework percentage.

---

## 6. API

```
GET /api/v1/analytics/repositories/{owner}/{repo}/engineering-metrics
  ?from=YYYY-MM-DD&to=YYYY-MM-DD
```

Half-open UTC interval `[from, to)`.

### Response shape (abridged)

```json
{
  "configured": true,
  "event_source": "github_actions",
  "deployment_frequency": { "available": true, "value": 2, "sample_complete": true },
  "lead_time_for_changes": { "available": true, "median": 24.0, "unit": "hours" },
  "production_deployment_failure_rate": {
    "available": true,
    "value": 33.3,
    "metric_kind": "operational_proxy"
  },
  "deployment_recovery_time": {
    "available": true,
    "median": 4.0,
    "metric_kind": "operational_proxy"
  },
  "code_churn": { "available": true, "total_churn": 42, "unit": "lines" },
  "file_revisit_rate": {
    "available": true,
    "value": 50.0,
    "revisit_window_days": 30,
    "disclaimer": "…NOT automatically bug fixes…"
  },
  "limits": {
    "github_requests_used": 12,
    "churn_requests_used": 5,
    "truncated": false
  },
  "warnings": []
}
```

Backward-compatible aliases: `change_failure_rate`, `failed_deployment_recovery_time` (same objects as the proxy metrics).

---

## 7. Data-quality semantics

Every top-level metric exposes: `available`, `value` (nullable), `unit`, `basis`, `sample_complete`, `warnings`, `reason`.

Rules:

- Unavailable → `value=null` (never fabricate zero).
- Genuine zero only when the sample is complete.
- Truncation / pagination caps → incomplete + warnings.
- GitHub permission / rate-limit errors propagate (403 / 429); not converted to empty success.
- Timestamp fallback sources are retained for failure/recovery samples.

### Retrieval vs timestamp-classification completeness

Production deployment metrics use **two independent completeness dimensions**:

1. **Retrieval completeness** (`production_sample_complete`): workflow pages retrieved without production pagination/permission failure.
2. **Timestamp-classification completeness** (`timestamp_classification_complete`): every retrieved production success/failure has a usable effective timestamp.

Effective timestamp priority (unchanged):

`completed_at` → `updated_at` → `run_started_at` → `created_at`

- Fallback timestamps (`updated_at` / `run_started_at` / `created_at`) are **classifiable** and may emit metric-specific fallback warnings (including DF and Lead Time).
- Fully undated / unparseable events are **unclassifiable**. They remain visible in deployment history collection but are **not** assigned to `[from, to)`.
- Unclassifiable production success/failure events set `unclassifiable_production_events` and force DF / Failure Rate / Recovery / Lead Time `sample_complete=false`. They are never invented into the reporting window.
- Code Churn and File Revisit are independent of deployment timestamp-classification completeness.

---

## 8. Request limits (defaults) & worst-case budget

| Setting | Default |
|---|---|
| `deployments_max_pages_per_workflow` | 3 |
| `deployments_github_per_page` | 50 |
| `metrics_max_compares_per_request` | 20 |
| `metrics_max_commit_pr_lookups` | 10 |
| `metrics_baseline_lookback_days` | 90 |
| `metrics_recovery_lookahead_days` | 90 |
| `metrics_churn_max_closed_pages` | 5 |
| `metrics_churn_max_detail_fetches` | 50 |
| `metrics_revisit_max_file_prs` × pages | 50 × 2 |

**Approximate worst case for one engineering-metrics call (ICP repo, 2 workflows):**

`1 repo + 2×3 run pages + 20 compares + 10 PR lookups + 5 closed-PR pages + 50 PR details + 80 file pages ≈ 172 GitHub requests`.

The UI may also call `/deployments` in parallel for the history table (~7 additional Actions requests). Prefer documenting this duplication; do not raise caps without cause.

---

## 9. Permissions

| Capability | Required for |
|---|---|
| Org/repo metadata read | Connection, repository list |
| Contents / PRs read | Code Churn, File Revisit, LT commit context |
| **Actions: Read** | Deployment Frequency, Lead Time, Failure Rate, Recovery, deployment history |

Without Actions: Read, engineering-metrics returns `403 github_permission_error` for configured ICP repos. Churn/revisit alone cannot complete the deploy metrics path when Actions collection fails closed.

---

## 10. Known limitations

- Actions Deployments / Environments API not used (ICP has none).
- Closed PR listing sorted by `updated` under page caps may miss older merges.
- File revisit under enrichment caps marks incomplete rather than guessing.
- Proxies are not incident-based DORA.
- File revisits are path-repeat signals only.
- Live Actions validation requires PAT Actions: Read (often missing on fine-grained tokens).

---

## 11. Testing

```bash
# Backend (from api/)
python -m pytest tests/unit -q

# Module 3 focused
python -m pytest tests/unit/test_phase3a_deployments.py \
  tests/unit/test_phase3b_dora_metrics.py \
  tests/unit/test_phase3c_failure_recovery.py \
  tests/unit/test_phase3d_churn_revisit.py \
  tests/unit/test_module3_integration.py -q

# Frontend (from ui/)
npm test
npm run typecheck
npm run build
```

All CI tests use mocked GitHub responses. Live smoke tests are manual and must not print PATs.

---

## 12. Frontend loading behaviour

The Engineering Metrics page loads `/deployments` and `/engineering-metrics` **independently**:

- Deployment history can render as soon as `/deployments` returns.
- Metric cards wait on `/engineering-metrics` (which may take ~1–2 minutes under live GitHub enrichment).
- Intentional AbortController cancellation (repo/date change, unmount) does not surface as an error.
- Browser abort **does not** stop in-flight server-side GitHub calls with the current architecture.

### Why history does not reuse `production_deployments`

`engineering-metrics.production_deployments` is a **production-success** support list for DF/LT. It omits development runs, failures, and the history endpoint’s environment/component/pagination filters. Sharing it for the history table would break those filters, so the standalone `/deployments` route remains the history source.

## 13. Future integration opportunities

- Incident / issue systems for authoritative CFR / MTTR.
- Optional persistence / scheduled refresh (explicitly out of Module 3 scope).
- Broader workflow allowlists beyond ICP.
