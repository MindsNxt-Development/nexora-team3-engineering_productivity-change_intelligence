# Module 3 Phase 3d — Code Churn & File Revisit Rate

## Important framing

**File Revisit Rate** measures repeated repository-relative path modification across distinct merged pull requests within a configured window.

It is **not**:

- A bug rate
- Proof of failed changes
- A definitive rework percentage
- An incident or defect metric

API and UI copy state this disclaimer explicitly.

## Code Churn

### Formula

For each eligible merged PR:

```
PR Churn = additions + deletions
```

Aggregate:

```
Total Code Churn = Σ PR Churn
Total additions  = Σ additions
Total deletions  = Σ deletions
Average churn    = mean(PR Churn) over measured PRs
Median churn     = median(PR Churn) over measured PRs
```

Primary source is **PR-level** GitHub detail fields (`additions`, `deletions`, `changed_files`). File-level additions/deletions are **never** added on top of PR totals (that would double-count).

### Inclusion criteria

- Merged PRs only (`merged_at` present)
- `merged_at` in reporting interval `[from, to)` (UTC, half-open)
- Exclude open, closed-unmerged, and draft PRs
- Deduplicate by PR number
- Respect repository boundary and request caps

### Missing size data

- Missing `additions` / `deletions` are **not** treated as zero
- Aggregate is marked `available=false`, `sample_complete=false`
- `measured_pr_count` and `missing_size_pr_count` report sample coverage
- Genuine zero churn is allowed only when the sample is complete (including zero eligible PRs)

### Renames and binary files (churn)

- Churn uses PR-level line totals reported by GitHub
- GitHub’s rename statistics are accepted as reported; we do **not** invent a full-file delete + full-file add
- Binary files may contribute `0`/`null` line counts from GitHub; we do not invent line counts
- Path identity for revisits is handled separately (below)

## File Revisit Rate

### Formula

```
File Revisit Rate (%) =
  Unique Revisited Files / Unique Files Touched × 100
```

- **Denominator:** unique normalized file identities touched by eligible merged PRs in `[from, to)`
- **Numerator:** identities that appear in at least two distinct merged PRs where a later merge is within `revisit_window_days` (default **30**) of an earlier merge
- A file counts **once** in the numerator even if revisited multiple times
- Same path repeated within one PR is **not** a revisit

### Historical lookback

- Fetch merged PRs from `from − revisit_window_days` through `to`
- Lookback-only PRs establish prior touches so a file is not misclassified as “new” when its previous modification fell just before the reporting window
- A revisit may pair a lookback PR with an in-window PR when the merge delta ≤ window
- Reporting window and lookback semantics are returned via `eligible_pr_count` and `lookback_pr_count`

### File identity and renames

- Repository-relative paths; separators normalized to `/`; case preserved
- When GitHub reports `status=renamed` with `previous_filename`, both paths are unioned into one identity
- Ambiguous renames (missing `previous_filename`) produce warnings and mark the sample incomplete
- We do not guess identity without rename metadata

### Matching rules

- Distinct merged PRs only
- Later merge must be strictly after earlier merge
- Window: `0 < delta_seconds ≤ revisit_window_days × 86400` (exact boundary included)
- Open / unmerged PRs excluded
- No inference from reopen events or review comments

## Data source & reuse

Uses existing `GitHubClient` methods:

- `list_pull_requests` (closed, paginated)
- `get_pull_request` (detail: additions/deletions/changed_files)
- `list_pull_request_files` (filename, previous_filename, status)

No new GitHub auth flows or duplicate clients.

## Request bounds (defaults)

| Setting | Default | Role |
|---|---|---|
| `metrics_revisit_window_days` | 30 | Revisit window & lookback depth |
| `metrics_churn_max_closed_pages` | 5 | Closed-PR list pages |
| `metrics_churn_closed_per_page` | 50 | Page size |
| `metrics_churn_max_prs` | 50 | Cap merged PRs kept after filter |
| `metrics_churn_max_detail_fetches` | 50 | PR detail budget |
| `metrics_revisit_max_file_prs` | 50 | PRs enriched with file lists (aligned with `metrics_churn_max_prs`) |
| `metrics_revisit_max_file_pages_per_pr` | 2 | File pages per PR |
| `metrics_files_per_page` | 100 | Files page size |

Truncation and request usage surface on `limits` / metric `warnings`. File-page truncation affects File Revisit completeness; it does **not** by itself invalidate Code Churn when PR details are complete.

## API

`GET /api/v1/analytics/repositories/{owner}/{repo}/engineering-metrics`

### Response excerpt

```json
{
  "code_churn": {
    "available": true,
    "value": 42.0,
    "total_churn": 42.0,
    "total_additions": 30.0,
    "total_deletions": 12.0,
    "average_churn_per_pr": 21.0,
    "median_churn_per_pr": 21.0,
    "eligible_pr_count": 2,
    "measured_pr_count": 2,
    "missing_size_pr_count": 0,
    "unit": "lines",
    "basis": "merged_pr_additions_plus_deletions",
    "sample_complete": true,
    "warnings": [],
    "pull_requests": []
  },
  "file_revisit_rate": {
    "available": true,
    "value": 50.0,
    "unit": "percentage",
    "unique_files_touched": 2,
    "unique_files_revisited": 1,
    "revisit_window_days": 30,
    "eligible_pr_count": 2,
    "lookback_pr_count": 0,
    "sample_complete": true,
    "disclaimer": "File revisits indicate repeated path modification across merged PRs. They are NOT automatically bug fixes, failed changes, or confirmed rework.",
    "warnings": [],
    "files": []
  }
}
```

## Known limitations

- Closed-PR listing is bounded; older merges beyond page/PR caps are omitted
- GitHub file pagination may truncate large PRs
- Rename chains without `previous_filename` cannot be joined safely
- Binary / generated files may inflate path revisit counts without meaningful line churn
- Metrics are live-fetched only (no PostgreSQL persistence in this phase)
- File revisits remain a path-repeat signal, not quality or defect proof

## Out of scope (Phase 3d)

- Incident integrations / authoritative DORA CFR-MTTR
- New deployment metrics, Team Insights, Engineering Intelligence, Change Intelligence, RCA
- ICP workflow or PAT storage changes
