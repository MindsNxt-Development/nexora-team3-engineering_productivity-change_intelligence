# Module 3 Phase 3b — Production Deployment Frequency & Lead Time for Changes

## Metric definitions

### Production Deployment Frequency

Count of **successful production** GitHub Actions deployment workflow runs whose effective completion timestamp falls in the requested UTC reporting window `[from, to)`.

**Formula**

```
DF_value = count(production AND status=success AND effective_at ∈ [from, to))
frequency_per_day = DF_value / period_days
```

Component breakdown:

```
frontend_count + backend_count = total
```

Totals are **component deployment events**, not deduplicated product releases. Frontend and backend runs are never merged into one release.

### Lead Time for Changes

Commit-to-production lead time:

```
LeadTime(commit) = production_deploy_effective_at − commit_author_datetime
```

Aggregates over eligible commits introduced between consecutive successful production deployments of the **same repository component**:

```
median_hours = median(LeadTime(commit) for eligible commits)
mean_hours   = mean(LeadTime(commit) for eligible commits)
value        = median_hours
```

## Deployment source and selection

Only verified ICP production workflows (Phase 3a config):

| Repo | Workflow | Branch | Component |
|---|---|---|---|
| `indiacollab/India-collaboration-frontend` | `production-frontend.yml` | `main` | frontend |
| `indiacollab/india-collaboration-backend` | `production-backend.yml` | `main` | backend |

Included:

- `status` completed + `conclusion` success

Excluded:

- Development workflows (`ICP-dev` / `ICP-Dev`)
- Failed, cancelled, timed_out, queued, in_progress
- CI (`ci.yml`)
- Duplicate `run_id` (reruns of the same workflow run count once)
- PR merge events (never inferred as deployments)

Same SHA deployed in two distinct successful runs counts **twice** for frequency.

### Effective deployment timestamp

Prefer, in order: `completed_at` → `updated_at` → `run_started_at` → `created_at`.  
Never use API retrieval / wall-clock time.

## Commit comparison methodology

For each successful production deployment in the reporting window:

1. Find the previous successful production deployment for the **same component** (baseline may be outside the window).
2. Call `GET /repos/{owner}/{repo}/compare/{previous_sha}...{head_sha}`.
3. Treat returned commits as newly introduced changes.
4. Deduplicate by commit SHA within a deployment.
5. Use GitHub commit **author date** (fallback: committer date) — never PR `created_at` / `merged_at`.
6. Compute lead time vs deployment effective timestamp.
7. Aggregate median/mean across eligible commits.

### Baseline selection

- Lookback window: `metrics_baseline_lookback_days` (default 90) before `from`.
- Baseline must be same component; frontend history never baselines backend (and vice versa).
- First deployment with no prior successful SHA → no lead-time sample for that deploy (not “all history is new”).

### Merge commits

Merge commits returned by compare are **included once** by SHA. `is_merge_commit` is true when `parents.length > 1`. Associated PRs may be attached via `GET /commits/{sha}/pulls` (bounded lookups) for supporting context only — PR timestamps are not used in the formula.

### Identical SHA redeploy

If `previous_sha == head_sha`, no new commits are introduced; the redeploy counts for DF but adds zero LT samples.

### Negative lead times

If `commit_time > deploy_time`, the commit is excluded with a data-quality warning. Negative values are never returned.

### Truncation

If GitHub reports `total_commits` / `ahead_by` greater than the returned `commits` array (cap 250), the comparison is marked incomplete and `sample_complete=false`.

## Date-window semantics

- `from` inclusive, `to` exclusive (UTC), same as Module 2 analytics.
- DF counts only production successes with effective_at in the window.
- LT evaluates deployments in the window but may use baselines before `from`.

## Incomplete data behaviour

| Condition | Deployment Frequency | Lead Time |
|---|---|---|
| Unconfigured repo | `available=false`, `value=null` | `available=false`, `value=null` |
| Actions **retrieval** truncated / incomplete | `available=false`, `value=null` | `available=false`, `value=null` |
| Retrieval complete, zero classifiable prod successes in window | `available=true`, `value=0` | `available=false`, `value=null` |
| Retrieval complete, samples present, truncated compare | N/A | `available=true` with measured values, `sample_complete=false` + warnings |
| Missing baseline / commit timestamps | N/A | excluded from sample + warnings |
| Unclassifiable production success/failure (no usable effective timestamp) | Dated-window count may remain `available`; `sample_complete=false` + warnings. Undated events are **not** placed in `[from, to)`. | Measured dated-window lead times may remain `available`; `sample_complete=false` + warnings |

Fallback timestamps (`updated_at` / `run_started_at` / `created_at`) are classifiable and may emit DF/Lead Time fallback warnings; they are distinct from fully missing timestamps.

**Never confuse unavailable with zero.** Unavailable always uses `null`. Genuine zero DF requires retrieval **and** timestamp-classification completeness.

## API

`GET /api/v1/analytics/repositories/{owner}/{repo}/engineering-metrics?from=&to=`

Phase 3a history endpoint remains unchanged:

`GET /api/v1/analytics/repositories/{owner}/{repo}/deployments`

### Example (truncated)

```json
{
  "configured": true,
  "range_from": "2024-06-01T00:00:00Z",
  "range_to": "2024-06-08T00:00:00Z",
  "deployment_frequency": {
    "available": true,
    "value": 2,
    "unit": "deployments",
    "frequency_per_day": 0.286,
    "by_component": { "frontend": 2, "backend": 0, "total": 2 },
    "sample_complete": true
  },
  "lead_time_for_changes": {
    "available": true,
    "value": 24.0,
    "median": 24.0,
    "mean": 30.0,
    "unit": "hours",
    "sample_count": 3,
    "sample_complete": true
  },
  "change_failure_rate": { "available": false, "value": null },
  "failed_deployment_recovery_time": { "available": false, "value": null }
}
```

## Known limitations

- GitHub compare returns at most 250 commits; large releases may be incomplete.
- Baseline lookback and Actions pagination bounds may omit older baselines.
- `completed_at` is often absent on Actions runs; `updated_at` is used as a completion proxy.
- CFR and recovery metrics are not calculated in Phase 3b.
- Per-repository endpoint: a frontend repo reports backend count as 0 (and vice versa).

## Measured vs incomplete

Measured values are only those derived from retrieved successful production runs and eligible commit timestamps. Warnings and `sample_complete=false` mark proxies/partial samples — they are not claimed as complete DORA scores.
