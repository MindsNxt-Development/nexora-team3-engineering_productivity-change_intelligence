# Change Intelligence Phases 1 and 2

Phase 3 mapping review is documented in [`CHANGE_INTELLIGENCE_PHASE3.md`](CHANGE_INTELLIGENCE_PHASE3.md).
Phase 4 task understanding and code-change analysis: [`CHANGE_INTELLIGENCE_PHASE4.md`](CHANGE_INTELLIGENCE_PHASE4.md).
Phase 5.1–5.2 repository snapshot provider and impact schemas: [`CHANGE_INTELLIGENCE_PHASE5_1_5_2.md`](CHANGE_INTELLIGENCE_PHASE5_1_5_2.md).
Phase 5.3.1–5.3.3 extraction schemas, inventory, AST parse, import/symbol extraction: [`CHANGE_INTELLIGENCE_PHASE5_3_1_5_3_3.md`](CHANGE_INTELLIGENCE_PHASE5_3_1_5_3_3.md).
Phase 5.3.4 import resolution: [`CHANGE_INTELLIGENCE_PHASE5_3_4.md`](CHANGE_INTELLIGENCE_PHASE5_3_4.md).
Phase 5.3.5 symbol reference and call extraction: [`CHANGE_INTELLIGENCE_PHASE5_3_5.md`](CHANGE_INTELLIGENCE_PHASE5_3_5.md).
Phase 5.3.6 dependency graph construction: [`CHANGE_INTELLIGENCE_PHASE5_3_6.md`](CHANGE_INTELLIGENCE_PHASE5_3_6.md).
Phase 5.3 overview (final integration): [`CHANGE_INTELLIGENCE_PHASE5_3.md`](CHANGE_INTELLIGENCE_PHASE5_3.md).
Phase 5.4 repository impact & task/PR scope: [`CHANGE_INTELLIGENCE_PHASE5_4.md`](CHANGE_INTELLIGENCE_PHASE5_4.md).
Phase 5.5.1 risk architecture & schemas: [`CHANGE_INTELLIGENCE_PHASE5_5_1.md`](CHANGE_INTELLIGENCE_PHASE5_5_1.md).
Phase 5.5.2 repository risk evaluators: [`CHANGE_INTELLIGENCE_PHASE5_5_2.md`](CHANGE_INTELLIGENCE_PHASE5_5_2.md).
Phase 5.5.3 CI validation risk evaluator: [`CHANGE_INTELLIGENCE_PHASE5_5_3.md`](CHANGE_INTELLIGENCE_PHASE5_5_3.md).
Phase 5.5.4 historical reliability risk evaluator: [`CHANGE_INTELLIGENCE_PHASE5_5_4.md`](CHANGE_INTELLIGENCE_PHASE5_5_4.md).
Phase 5.5.5 overall risk aggregation: [`CHANGE_INTELLIGENCE_PHASE5_5_5.md`](CHANGE_INTELLIGENCE_PHASE5_5_5.md).
Phase 5.5.6 risk assessment integration: [`CHANGE_INTELLIGENCE_PHASE5_5_6.md`](CHANGE_INTELLIGENCE_PHASE5_5_6.md).
Phase 5.6.1 test discovery contracts: [`CHANGE_INTELLIGENCE_PHASE5_6_1.md`](CHANGE_INTELLIGENCE_PHASE5_6_1.md).

## Scope

Change Intelligence (CI) is an additive module under `app/change_intelligence`. It assembles source context for a pull request and reports what was resolved. It does not analyze scope, infer dependencies, score risk, or call an LLM. Durable database persistence remains disabled; Phase 3 adds only an in-memory development/test review store.

The current default providers are deterministic local fixtures. No Team 1, Team 2, production, or live GitHub service is contacted. The fixture IDs beginning with `team1:`, `team2:`, and `github:` belong to these mock contracts. They are not production IDs. Team 2 fixture records carry explicit references to the Team 1 fixture IDs; CI does not derive or guess identity mappings.

## Architecture and request flow

```text
GET /api/v1/change-intelligence/contexts/{repository_id}/pull-requests/{number}
  -> CI FastAPI router and dependency graph
  -> PullRequestProvider loads repository, PR, branches, commits, files and diffs
  -> ProjectTaskProvider resolves the PR-to-task link and task-to-project ID
  -> OrganizationProvider resolves project organization and task employee IDs
  -> ChangeIntelligenceService returns normalized context plus provenance/completeness
```

Provider contracts are in `app/change_intelligence/providers/contracts.py`:

- `OrganizationProvider`: Team 1 organization and employee records.
- `ProjectTaskProvider`: Team 2 projects, tasks, assignments, task activity, and explicit PR-to-task resolution.
- `PullRequestProvider`: GitHub repositories and pull request bundles, including branch, commit, changed-file, and diff data.

Each source owns its identifiers. `ReferenceResolution` reports resolved, missing, ambiguous, or unavailable links with candidate IDs when the source reports ambiguity. The context service follows only provider-supplied IDs. A missing or ambiguous reference produces a partial context and a completeness report. Provider metadata reports available, partial, or unavailable reads. Provider exceptions from list/detail APIs return HTTP 503 with a CI-specific error body; failures while enriching an otherwise available pull request are represented in provider metadata and unresolved references.

Mock implementations are in `providers/mock.py`. They return stable fixture IDs and fixed record timestamps. Each dependency request creates fresh provider objects. Unit tests use these local providers and make no network calls.

## Canonical schemas

CI Pydantic schemas live in `schemas/context.py` and do not import EP ORM models or DORA response schemas. The context includes organization, employee, project, task, task activity, repository, branches, pull request, commits, changed files/diffs, provider metadata, and completeness information.

Team 1 employee IDs remain distinct from GitHub actor IDs. The task assignee and task creator are separate employee references. The PR creator and each commit author are separate GitHub actor records. No database persistence is introduced.

## API

All routes are under `/api/v1/change-intelligence`:

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | CI module health, phase and feature status |
| GET | `/status` | Status alias for CI module |
| GET | `/organizations` | List Team 1 organizations |
| GET | `/organizations/{organization_id}` | Read one organization |
| GET | `/employees?organization_id=...` | List Team 1 employees, optionally scoped |
| GET | `/projects?organization_id=...` | List Team 2 projects, optionally scoped |
| GET | `/tasks?project_id=...` | List Team 2 tasks, optionally scoped |
| GET | `/repositories` | List GitHub repositories |
| GET | `/pull-requests?repository_id=...` | List pull requests, optionally scoped |
| GET | `/contexts/{repository_id}/pull-requests/{number}` | Assemble source context for one PR |

Endpoints are read-only. Unknown organization and pull request records return 404 with CI-specific `code` and `message` fields. Provider errors return 503 with `{ "code": "ci_provider_unavailable", "message": "...", "provider": "..." }`.

## Dependency injection and replacing mocks

`api/dependencies.py` exposes `get_change_intelligence_providers`, which supplies the local fixture bundle, and `get_change_intelligence_service`, which builds the service from that bundle. Tests can replace the provider dependency through FastAPI's `app.dependency_overrides`.

Future integrations should implement the three provider protocols, preserve IDs from their owning systems, and be selected by changing only the CI provider factory/configuration. They should return explicit unresolved results rather than inventing an identity mapping. The API and context assembly service can continue to depend on the same interfaces. No credentials or external service configuration is needed for Phase 1.

## Running the mock providers and CI tests

From `api/`:

```bash
source .venv/bin/activate
uvicorn app.main:app --reload
```

The API defaults to local CI mock providers. Run CI tests with:

```bash
pytest tests/unit/change_intelligence
```

Run all backend tests with `pytest` from `api/`. Frontend tests run with `npm test` from `ui/`.

## Frontend integration boundary

Phase 1 does not add a page or navigation item. The existing React router is declared in `ui/src/App.tsx` and places feature routes inside the shared `AppShell`. Primary navigation lives in `ui/src/components/layout/AppShell.tsx`. Feature API calls use the shared `ui/src/services/apiClient.ts` helper, and feature components/pages and their Vitest tests live under `ui/src/features/`.

For a later UI phase, place CI code under `ui/src/features/change-intelligence/`, add its route inside the existing `AppShell` route, and add a navigation item in `AppShell`. Reuse `apiRequest` for API calls and the existing common loading/state components. This documentation is the only change under the frontend source tree in Phase 1.

## Phase 2 canonical context

The API continues to serialize the Phase 1 `AnalysisContext` model. CI also exports the domain name `ChangeIntelligenceContext` as an alias to that model so the Phase 1 OpenAPI response shape remains anchored to the original schema name. Phase 2 only adds JSON fields; the existing context fields and routes remain present.

The normalized context now contains:

- Organization and relevant employees, including source employee IDs and `manager_employee_id` reporting links.
- The primary project and task, related task records, and child tasks through `parent_task_id`.
- Current assignments separately from activity-derived assignment history.
- The primary repository and related task repositories.
- The primary PR, associated PRs, contributors, base/head branches, commits, changed files, and available diffs.
- Explicit task-to-PR, task-to-repository, task-to-commit, and employee-to-task relationship records.
- Provider state, source provenance, timestamps, unresolved references, and data-quality issues.

PR creators, GitHub contributors, commit authors, task creators, current assignees, and historical assignees remain separate fields and roles. The service does not map a GitHub actor to a Team 1 employee by matching names or logins.

## Normalization and data quality

- Source IDs are preserved verbatim. CI does not manufacture replacement Team 1, Team 2, or GitHub IDs.
- Timestamp fields are normalized to UTC. Naïve timestamps are interpreted as UTC; offset timestamps are converted to UTC.
- Exact duplicate source records are collapsed and reported. Non-identical records with the same source ID are retained as variants and reported in `data_quality_issues.source_variants`; CI does not choose a winning record silently.
- Missing optional metadata stays `null` or an empty list as appropriate and adds a machine-readable data-quality issue. Missing required relationships remain in `completeness.unresolved_references`.
- Missing employees, tasks, projects, and repositories are reported with their original source IDs. Conflicting assignment snapshots keep both the current task assignee and the activity-derived assignment value.
- Context enrichment continues when one provider read fails. The usable records are returned with provider state `partial` or `unavailable` and unresolved references; a failed initial GitHub PR lookup still returns an HTTP provider error.

## Relationship mapping

`services/relationship_mapping.py` owns CI mapping rules. It resolves only IDs supplied by a provider:

1. Explicit Team 2 task IDs in pull-request metadata or supported base/head branch metadata.
2. The Team 2 provider's explicit PR-to-task resolution.
3. No other mapping rule is configured in Phase 2.

Different explicit IDs or a disagreement between explicit metadata and Team 2 are marked `conflicting`. Multiple provider candidates are marked `ambiguous`. A missing reference is `missing`; a source call that could not be completed is `unavailable`; successfully joined IDs are `resolved`. Candidate source IDs and a short explanation are retained. Filenames, titles, branch-name pattern matching, PR creators, and commit authors are not used to infer task associations.

Task-to-repository links come from Team 2's `repository_ids`; verified PR-to-task links also retain the GitHub repository IDs and their two-source provenance. Task commits are connected through their PR and repository IDs. One employee can therefore have multiple task relationships, one task can point to multiple repositories and PRs, and a PR can retain several commits and contributors without collapsing their roles.

Current assignment comes from `TaskContext.assignee_employee_id`. History is built from Team 2 task activity events that carry previous and new assignee IDs. If the final event disagrees with current task state, both records remain visible and the context receives a `conflicting_assignment` issue.

## Phase 2 mock scenario coverage

The default local fixture set is deterministic and uses mock-owned IDs with explicit Team 1, Team 2, and GitHub source prefixes plus `ci-fixture` labels. It includes:

| Fixture | Scenario |
| --- | --- |
| Task `team2:task:ci-fixture` | Two PRs in the first repository, another PR in a second repository, two commits, three contributors, and an explicit PR metadata task reference |
| Task `team2:task:ci-fixture-subtask` | Child task assigned to the same employee, exposing a one-employee/multiple-task relationship |
| PR 7 in the second repository | Branch metadata task reference corroborated by the explicit Team 2 provider association |
| PR 44 | No task reference; association remains `missing` |
| PR 45 | Different PR and branch task references; association remains `conflicting` |
| PR 48 | Team 2 supplies two candidate tasks; association remains `ambiguous` |
| Task `team2:task:ci-fixture-missing-employee` / PR 46 | Missing Team 1 employee reference is retained and reported |
| Task `team2:task:ci-fixture-assignment-conflict` / PR 47 | Team 2 provider-only task mapping and conflicting current/history assignees |

The tests also inject duplicate records, sparse GitHub metadata, and unavailable providers. All mocks are local and make no network calls.

## Phase 2 API compatibility

No endpoint or route path changed. `GET /contexts/{repository_id}/pull-requests/{number}` retains the Phase 1 keys (`schema_version`, `requested_at`, organization/project/task, task activity and roles, repository/PR/branches, commits/files, provider metadata, and completeness) and adds normalized relationships, employee reporting, task references, assignments, related PR/repository/commit data, and `data_quality_issues`. Existing list endpoints retain their response forms while source schemas gain optional/additive properties.

Task association metadata is included in the context response; internal provider class names and implementation types are not exposed. The API remains read-only and has no CI persistence or analysis scoring.

## Phase 2 limitations

Related PR discovery is scoped to the primary task's source-declared repository IDs and the target repository. Provider list contracts do not yet include pagination or completeness cursors, so a future real provider must report partial reads through provider state and unresolved references. No production provider is configured in Phase 2.
