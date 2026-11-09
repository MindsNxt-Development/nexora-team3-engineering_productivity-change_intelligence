# Module 2 — PR & Workflow Analytics

Live, bounded PR workflow analytics for a single repository. GitHub remains the
source of truth. Engineering records are **not** persisted.

## Endpoint

`GET /api/v1/analytics/repositories/{owner}/{repo}/pr-workflow`

Query params:

| Param | Meaning |
|---|---|
| `from` | Range start (UTC ISO-8601 or `YYYY-MM-DD`). Default: 30 days before `to`. |
| `to` | Range end (exclusive). Default: now (UTC). |

Date window semantics: half-open interval **`[from, to)`** applied to `merged_at`
for throughput and cycle-time eligibility.

## GitHub PAT permissions

Fine-grained PAT with organisation access plus:

- Organisation → Members: Read
- Repository → Metadata: Read
- Repository → Contents: Read
- Repository → Pull requests: Read

Timeline enrichment uses `GET /repos/{owner}/{repo}/issues/{number}/timeline`
with the same authenticated client.

## Request bounds (defaults)

| Setting | Default | Purpose |
|---|---|---|
| `ANALYTICS_MAX_OPEN_PRS` | 30 | Open PR list page size |
| `ANALYTICS_MAX_CLOSED_PRS` | 30 | Closed PR list cap |
| `ANALYTICS_MAX_CLOSED_PAGES` | 2 | Closed PR pagination pages |
| `ANALYTICS_MAX_DETAIL_FETCHES` | 30 | PR detail enrichment |
| `ANALYTICS_MAX_REVIEW_FETCHES` | 30 | PR review enrichment |
| `ANALYTICS_REVIEWS_PER_PAGE` | 100 | Reviews page size (one page) |
| `ANALYTICS_MAX_TIMELINE_PRS` | 30 | Timeline enrichment PR cap |
| `ANALYTICS_MAX_TIMELINE_PAGES` | 2 | Timeline pages per PR |

Worst-case GitHub request estimate (defaults):

1. Open PR list: **1**
2. Closed PR list: up to **2**
3. Detail fetches: up to **30**
4. Review fetches: up to **30**
5. Timeline pages: up to **30 × 2 = 60**

**Total ≤ ~123** requests per analytics call (no duplicate timeline/review
fetches; no background jobs).

## Metrics

### Phase 1 (unchanged formulas where noted)

| Metric | Formula / basis |
|---|---|
| Open PR age | Age from `created_at` to `as_of`; draft/ready buckets |
| PR size | Average additions/deletions/files/lines from PR detail |
| Throughput | Count of PRs with `merged_at` in `[from, to)` |
| Cycle time (fallback) | `merged_at − created_at` |
| Time to first review (fallback) | First qualifying review `submitted_at − created_at` |
| Review activity | Counts of submitted / approved / changes-requested / unique reviewers |

Qualifying review states: `APPROVED`, `CHANGES_REQUESTED`, `COMMENTED`.  
Excluded: `PENDING`, self-reviews.

### Phase 2b — Ready-for-review timing

Timeline events: `ready_for_review`, `convert_to_draft`.

Selection: last uninterrupted ready period before merge (or `as_of` for open PRs).

| Metric | Primary | Fallback |
|---|---|---|
| Cycle time | `merged_at − ready_for_review_at` | `merged_at − created_at` |
| Time to first review | First qualifying review **≥ ready_at** − ready_at | Phase 1 created_at basis |

Response exposes `primary_count`, `fallback_count`, and per-PR basis labels.  
Timeline failed/incomplete → created_at fallback with `sample_complete=false`.  
Successful empty timeline with no ready event is **not** a retrieval failure.

### Phase 2c — Reopening

Counts normalized `reopened` timeline events only (deduped by event id).  
Does **not** infer reopening from PR state, `closed_at`, or `merged_at`.

- Complete timeline + zero events → `reopened_at_least_once=false`
- Failed / truncated timeline → unavailable (`null`), never fabricated zero

### Phase 2d — Review-request waiting time

Events: `review_requested`, `review_request_removed` + existing PR reviews.

`review_wait_hours = review.submitted_at − matched_request.created_at`

- Match by individual reviewer login only
- Team-only requests are not mapped to users
- Cancelled requests are excluded
- Ambiguous matches are unavailable (not guessed)
- `fallback_count` is always 0 (no created_at fallback for this metric)
- Measures matched individual waits only — not total PR wait for all reviewers

## Missing data and completeness

- Missing timestamps stay `null`; never coerced to zero
- Negative durations are excluded
- `sample_complete=false` when list caps, timeline caps/failures, or enrichment budgets omit data
- Timeline failure ≠ successful empty timeline
- Fallbacks are explicitly labelled (`created_at` / `cycle_time_fallback`)

## Known limitations

- Single-repo, live fetch only (no persistence, Redis, Celery, or SQL)
- Bounded samples may omit older closed PRs (`truncated` / incompleteness flags)
- Team review requests are not attributed to individuals
- Ready-for-review primary basis requires timeline `ready_for_review` events
- No DORA, Change Intelligence, RCA, or Team 1/2 integration in this module
