# Module 3 Phase 3a — GitHub Actions Deployment Integration

## Deployment source

ICP deployments are recorded as **GitHub Actions workflow runs**, not GitHub Deployments API objects and not GitHub Environments.

Nexora retrieves runs live via the existing authenticated `GitHubClient`. Engineering events are **not** persisted in PostgreSQL.

## Verified workflow configuration

Only the following workflows are treated as deployment events:

| Repository | Workflow file | Environment | Component | Expected branch |
|---|---|---|---|---|
| `indiacollab/India-collaboration-frontend` | `.github/workflows/deploy-frontend.yml` | development | frontend | `ICP-dev` |
| `indiacollab/India-collaboration-frontend` | `.github/workflows/production-frontend.yml` | production | frontend | `main` |
| `indiacollab/india-collaboration-backend` | `.github/workflows/deploy-backend.yml` | development | backend | `ICP-Dev` |
| `indiacollab/india-collaboration-backend` | `.github/workflows/production-backend.yml` | production | backend | `main` |

Notes:

- Frontend uses `ICP-dev`; backend uses `ICP-Dev`. Casing is preserved and enforced.
- Backend `ci.yml` is **not** a deployment workflow and is never requested.
- Unconfigured repositories return `configured: false` without guessing.

Configuration lives in `api/app/core/deployment_workflows.py`.

## Environment and component classification

Classification comes **only** from the verified workflow config:

- Environment: `development` | `production`
- Component: `frontend` | `backend`

Arbitrary workflow names or `main` branch pushes outside the verified list are not deployments.

## GitHub Actions API

Endpoint used:

`GET /repos/{owner}/{repo}/actions/workflows/{workflow_filename}/runs`

Supported query parameters:

- `branch` — expected branch for that workflow
- `created` — `YYYY-MM-DD..YYYY-MM-DD` (UTC calendar days)
- `page` / `per_page`
- `exclude_pull_requests=true`

Client method: `GitHubClient.list_workflow_runs`.

Request bounds (settings):

- `deployments_max_pages_per_workflow` (default 3)
- `deployments_github_per_page` (default 50)

## Required PAT permission

Fine-grained PAT needs repository-level **Actions: Read**.

Not required:

- Actions write
- Secrets
- SSH
- Deployments write

A missing Actions permission returns HTTP **403** with an actionable message (`github_permission_error`).

## Status mapping

| GitHub Actions run | Normalized status |
|---|---|
| completed + success | `success` |
| completed + failure | `failure` |
| completed + cancelled | `cancelled` |
| completed + timed_out | `timed_out` |
| completed + neutral | `neutral` |
| in_progress | `in_progress` |
| queued / waiting / requested / pending | `queued` |
| other / unknown | `unknown` |

Queued, cancelled, and in-progress runs are **not** successful deployments. Failed runs are preserved separately.

## API contract

`GET /api/v1/analytics/repositories/{owner}/{repo}/deployments`

Query parameters:

- `from`, `to` — UTC ISO-8601 or `YYYY-MM-DD` (from inclusive, to exclusive)
- `environment` — optional `development` | `production`
- `component` — optional `frontend` | `backend`
- `status` — optional normalized status
- `page`, `per_page`

### Example response (truncated)

```json
{
  "owner": "indiacollab",
  "repo": "India-collaboration-frontend",
  "repository_full_name": "indiacollab/India-collaboration-frontend",
  "configured": true,
  "configuration_message": null,
  "range_from": "2024-06-01T00:00:00Z",
  "range_to": "2024-06-08T00:00:00Z",
  "as_of": "2024-06-08T12:00:00Z",
  "data_freshness": "live_github_actions",
  "event_source": "github_actions",
  "items": [
    {
      "deployment_id": "indiacollab/India-collaboration-frontend/actions/123",
      "workflow_name": "Deploy Frontend (Production)",
      "workflow_path": ".github/workflows/production-frontend.yml",
      "run_id": 123,
      "head_sha": "abc…",
      "head_branch": "main",
      "environment": "production",
      "component": "frontend",
      "status": "success",
      "conclusion": "success",
      "event_source": "github_actions"
    }
  ],
  "page": 1,
  "per_page": 30,
  "has_next": false,
  "total_matched": 1,
  "limits": {
    "max_pages_per_workflow": 3,
    "github_requests_used": 3,
    "truncated": false
  },
  "completeness": {
    "sample_complete": true,
    "workflows_attempted": 1,
    "workflows_succeeded": 1
  },
  "metrics": {
    "deployment_frequency": {
      "available": true,
      "value": null,
      "unit": "deployments",
      "basis": "github_actions_production_runs",
      "sample_complete": true
    },
    "lead_time_for_changes": {
      "available": false,
      "value": null,
      "reason": "Pending Phase 3b."
    },
    "change_failure_rate": {
      "available": false,
      "value": null
    },
    "failed_deployment_recovery_time": {
      "available": false,
      "value": null
    }
  },
  "warnings": []
}
```

Unavailable metrics always use `value: null` — never a fabricated `0`.

## Data-quality semantics

- Permission denied → HTTP 403 (not an empty success list).
- Repository not found → HTTP 404.
- Workflow not found → included in completeness/`warnings`; history may still return other workflows.
- Empty history → `items: []` with `configured: true` when workflows are known.
- Pagination truncation → `limits.truncated=true`, `completeness.sample_complete=false`.
- Missing timestamps are left null (not fabricated).
- Duplicate run IDs are de-duplicated.

## Known limitations

- No complete Deployment Frequency aggregation in Phase 3a (`value` remains null).
- Lead Time, Change Failure Rate, and Recovery Time are unavailable/partial contracts only.
- Failed deploy runs are **not** authoritative production incidents.
- Next successful deploy is **not** recorded as incident recovery.
- ICP has no formal rollback/recovery workflow events.
- History depth is bounded by Actions API pagination settings.

## Future DORA calculation dependencies (Phase 3b+)

1. Count successful **production** workflow runs for Deployment Frequency.
2. Link `head_sha` to originating PR/commit timestamps for Lead Time.
3. Define a defensible change-failure signal (incidents or stricter deploy-failure policy).
4. Define recovery events independently of “next green deploy”.

## Frontend

Route: `/engineering-metrics`

Shows:

- Metric readiness cards (no zero placeholders)
- Deployment history table with environment/component/status/branch/SHA/time/workflow link
- Actions permission and empty states
