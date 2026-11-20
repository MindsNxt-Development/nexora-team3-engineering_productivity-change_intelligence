# Module 3 Phase 3c — Production Deployment Failure & Recovery Metrics

## Important framing

These metrics are **operational proxies** derived from GitHub Actions production workflow conclusions.

They are **not**:

- Authoritative incident-based DORA Change Failure Rate
- Authoritative incident MTTR / recovery time
- Proof that a later green deploy resolved a production incident

Labels in the API and UI state this explicitly (`metric_kind: operational_proxy`, `dora_disclaimer`).

## Formulas

### Production Deployment Failure Rate

```
FailureRate (%) =
  FailedProductionRuns / CompletedProductionRuns × 100

CompletedProductionRuns = SuccessRuns + FailureRuns
```

**Included in denominator:** production workflow runs with normalized status `success` or `failure`.

**Included in numerator:** `failure` only.

**Excluded from this formula (still preserved in deployment history):**

- cancelled
- timed_out
- neutral
- queued / in_progress / unknown
- development workflows
- CI workflows

Component breakdown is calculated independently for `frontend` and `backend`.

### Deployment Recovery Time (Proxy)

```
RecoveryHours(failure) =
  effective_at(next_success) − effective_at(failure)
```

Aggregates:

```
value = median(RecoveryHours for matched failures)
mean  = mean(RecoveryHours for matched failures)
```

## Recovery matching methodology

**Chosen method: next-success forward match**

For each failed production deployment in the reporting window `[from, to)`:

1. Restrict candidates to the **same repository component** (never cross frontend/backend).
2. Find the earliest successful production deployment with effective time **strictly after** the failure (same timestamp uses higher `run_id` as tie-break).
3. Pair failure → that success.
4. If no later success exists in the lookback/lookahead window, leave the failure **unmatched** (`recovery_hours = null`). Never assign zero.

### Multiple failures before one success

Each failure is paired independently to the same next success when that success is the earliest later green run for all of them.

Those pairs are flagged `shared_recovery_success=true` and warnings note that a single success is **not independent incident proof** for each failure.

### Lookahead

Fetch window extends `metrics_recovery_lookahead_days` (default 90) past `to` so a failure near the end of the reporting period can still match a later success.

## Timestamp selection

| Priority | Source | Exact completion? |
|---|---|---|
| 1 | `completed_at` | Yes |
| 2 | `updated_at` | No (fallback) |
| 3 | `run_started_at` | No (fallback) |
| 4 | `created_at` | No (fallback) |

Rules:

- Original GitHub timestamps are preserved on the event.
- Metric samples expose `failure_timestamp_source` / `recovery_timestamp_source`.
- Any non-`completed_at` source emits a warning: fallback is never silently labeled as exact completion.
- Wall-clock / API retrieval time is never used.

## Completeness rules

| Condition | Failure rate | Recovery time |
|---|---|---|
| Incomplete Actions **retrieval** | `available=false`, `value=null` | `available=false`, `value=null` |
| Retrieval complete, zero classifiable success+failure in window | `available=false`, `value=null` | N/A / unavailable |
| Retrieval complete, ≥1 classifiable completed, zero failures | `available=true`, `value=0` | unavailable if no failures |
| Matched recovery samples | N/A | `available=true` with median/mean |
| Unmatched failures only | N/A | `available=false`, `value=null` (not zero) |
| Any unmatched failure among matches | N/A | `sample_complete=false` |
| Unclassifiable production success/failure (all timestamps missing/invalid) | Measured dated-window values may remain `available`; `sample_complete=false` + warnings | Unclassifiable failures recorded as unmatched (`failure_timestamp_source=missing`); `sample_complete=false` |

Unavailable is always `null`. Genuine zero failure rate requires retrieval **and** timestamp-classification completeness, plus `completed_deployments ≥ 1` in the reporting window.

Fallback timestamps (`updated_at` / `run_started_at` / `created_at`) are **not** unclassifiable; they keep the event in-window when the fallback falls in `[from, to)` and emit proxy warnings.

## API

Same endpoint as Phase 3b:

`GET /api/v1/analytics/repositories/{owner}/{repo}/engineering-metrics`

New primary fields:

- `production_deployment_failure_rate`
- `deployment_recovery_time`

Aliases (same objects) for compatibility:

- `change_failure_rate`
- `failed_deployment_recovery_time`

### Example (truncated)

```json
{
  "production_deployment_failure_rate": {
    "available": true,
    "value": 33.333,
    "unit": "percentage",
    "metric_kind": "operational_proxy",
    "failed_deployments": 1,
    "successful_deployments": 2,
    "completed_deployments": 3,
    "by_component": {
      "frontend": { "available": true, "value": 33.333, "failed_deployments": 1 },
      "backend": { "available": false, "value": null }
    },
    "sample_complete": true
  },
  "deployment_recovery_time": {
    "available": true,
    "value": 4.0,
    "median": 4.0,
    "mean": 4.0,
    "unit": "hours",
    "metric_kind": "operational_proxy",
    "matching_methodology": "next_success_forward_match: ...",
    "matched_failures": 1,
    "unmatched_failures": 0,
    "matches": [
      {
        "failure_deployment_id": ".../actions/12",
        "recovery_deployment_id": ".../actions/13",
        "recovery_hours": 4.0,
        "matched": true,
        "shared_recovery_success": false,
        "failure_timestamp_source": "completed_at",
        "recovery_timestamp_source": "updated_at"
      }
    ]
  }
}
```

## Limitations

- Actions often omit `completed_at`; `updated_at` fallback is common and warned.
- Shared next-success pairing overstates independent recoveries when many failures share one green run.
- Cancelled/timed-out runs are excluded from the failure-rate formula by design.
- Pagination / permission gaps make both metrics unavailable (not zero).
- Not suitable as a substitute for incident management DORA metrics.

## Relation to Phase 3a / 3b

- Reuses deployment configuration, normalization, and collection.
- Extends the same engineering-metrics endpoint.
- Does not change Deployment Frequency or Lead Time formulas.
