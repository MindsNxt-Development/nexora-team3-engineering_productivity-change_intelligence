# Change Intelligence — Module 10: Validation & CI Evidence

## 1. Objective

Module 10 explains **what validation evidence exists** for a proposed code change. It is deterministic and only interprets evidence. It answers:

- which CI checks are associated with the repository and revision;
- which are required, optional, or of unknown requirement;
- which are configured, which actually ran, and which results were observed;
- which Phase 5.6 test recommendations have explicit, verifiable execution evidence;
- which evidence is missing, incomplete, unavailable, duplicated, conflicting, mismatched, or ambiguous.

It **does not** score risk, change recommendation priority, aggregate readiness, block merges, or decide deployments.

## 2. Architecture and service boundaries

| Layer | File | Responsibility |
|---|---|---|
| Schema | `app/change_intelligence/schemas/validation_evidence.py` | Module 10 contracts (schema version `10.0`) |
| Analysis | `app/change_intelligence/analysis/validation_evidence.py` | `assess_validation_evidence(...)`: a pure, deterministic function with no I/O |
| Service | `app/change_intelligence/services/validation_evidence.py` | `ValidationEvidenceService`: collects CI evidence (supplied, or from the injected provider), then calls the analysis function |
| DI | `app/change_intelligence/api/dependencies.py` | `get_validation_evidence_service` (FastAPI `Depends`) and `create_validation_evidence_service` (internal/tests) |
| Fixtures | `app/change_intelligence/providers/mock_validation_evidence_fixtures.py` | Deterministic evidence, `FixtureContinuousIntegrationProvider`, `FailingContinuousIntegrationProvider` |

The service:

- reuses supplied `ci_validation` as-is and does not call the provider;
- otherwise calls `get_validation_for_pull_request` (with `expected_commit_sha=revision`) when a PR number is given, else `get_validation_for_revision`;
- records provider exceptions as `provider_status=failed`. It never treats them as passing, which follows the Phase 5.5.6 convention;
- uses supplied Phase 5.6 output and never reruns discovery, relationship analysis, impact mapping, prioritization, or reliability.

There is no public HTTP route, no frontend change, no persistence, and no new orchestration framework.

## 3. Existing contracts reused

| Contract | Origin | Use in Module 10 |
|---|---|---|
| `ContinuousIntegrationValidationResult`, `ContinuousIntegrationCheckEvidence` | Phase 5.5.3 | Canonical CI checks, read as-is |
| `ContinuousIntegrationCheckStatus` | Phase 5.5.3 | Mapped one-to-one onto observed results |
| `ContinuousIntegrationCheckRequirement`, `ContinuousIntegrationRequirementProvenance` | Phase 5.5.3 | Required/optional/unknown. Carried through unchanged and never upgraded |
| `ContinuousIntegrationProvider` protocol + `MockContinuousIntegrationProvider` | Phase 5.5.3 | Evidence source, injected through the existing `get_continuous_integration_provider` |
| `TestPrioritizationResult` / `PrioritizedTestRecommendation` | Phase 5.6.5 | Recommendation identities only |
| `TestRecommendationPipelineResult` | Phase 5.6.7 | Alternative input. Its `.recommendations` are used |
| `CanonicalContext` | Phase 1 | Base for all schemas (UTC timestamps, `extra="forbid"`) |

No existing schema, evaluator, mock, or service was changed. The only change to an existing file is an additive one: two new functions and one import in `api/dependencies.py`.

## 4. CI evidence model

### A. Check identity (`CheckValidationAssessment`)
`check_id`, `name`, `repository_id`, `revision` (commit SHA), `pull_request_number`, `provider`, `workflow_name`, `run_id`, `execution_id`, `source_url`, `source_reference`, `started_at`, `completed_at`.

`execution_id` comes from an explicit `CheckExecutionRecord` when one exists. Otherwise it is the provider's `external_id`.

### B. Requirement
`requirement` and `requirement_provenance` are copied from Phase 5.5.3. A check is **never** inferred to be required because it exists or because it failed. `unknown` raises an `unknown_requirement` issue.

### C. Configuration and execution (separate dimensions)
- `configuration_status`: `configured` / `not_configured` / `unknown`, with `configuration_basis`:
  1. `configuration_record`: an explicit `CheckConfigurationRecord`, matched by exact `check_id`, or failing that by exact check name;
  2. `required_check_configuration`: the name appears in the envelope's `required_check_names` (exact match);
  3. `provider_requirement_provenance`: the provider says the designation came from branch protection or a configured list;
  4. otherwise `unknown`.
- `execution_status`: `executed` / `not_executed` / `unknown`, with `execution_basis`:
  1. `explicit_execution_record`: a `CheckExecutionRecord` for the `check_id`. If several records disagree, the status is `unknown` and the conflict is reported;
  2. `provider_conclusion`: `passed`/`failed` → executed (only a completed run produces these); `skipped` → not executed; `cancelled` with a recorded start → executed;
  3. everything else (`pending`, `missing`, `cancelled` with no start) → `unknown`.

Configuration **never** implies execution.

### D. Observed result
`passed`, `failed`, `pending`, `cancelled`, `skipped`, `missing`, `unavailable`, `unknown`. `source_status` keeps the raw provider value. Missing or unavailable results are never turned into `passed`. `result_observed` is true when a result or execution record was received: passed, failed, pending, cancelled, or skipped.

### E. Recommendation traceability inputs
- `TestExecutionRecord`: an authoritative record that a specific test ran (for example, an ingested test report). It is keyed by the exact Phase 5.6 `test_case_id` or `test_file_id`.
- `RecommendationValidationLink`: an explicit relationship. The subject is a `recommendation_id`, or an exact `test_case_id`/`test_file_id`. The target is a `check_id`, `execution_id`, and/or `test_execution_id`.

## 5. Recommended, configured, executed, observed, covered

Every `RecommendationValidationTrace` carries these as **separate booleans**:

| Concept | Meaning in Module 10 |
|---|---|
| `recommended` | A Phase 5.6 recommendation exists (always true for a trace) |
| `configured` | A valid linked target has `configuration_status=configured` |
| `executed` | A valid linked target has `execution_status=executed` |
| `observed` | An executed valid target has a conclusive result (passed/failed/cancelled/skipped) |
| `covered` | Explicit relationship **and** executed **and** observed, for the same repository and revision |

A schema validator rejects `covered=true` unless that whole chain holds. "Covered" means traceability only. It is **not** line, branch, or behavioural code coverage. No measured coverage is claimed anywhere, and the output contains no coverage-measurement fields.

Trace statuses:

| Status | When |
|---|---|
| `covered` | Explicit relationship → executed evidence with an observed result. The result may be `failed` |
| `linked_not_executed` | Explicit relationship → evidence that explicitly did not run (for example, configured but skipped) |
| `linked_execution_unknown` | Explicit relationship → evidence whose execution or result is not established (for example, pending) |
| `unresolved` | The relationship's target is missing, or the target or recommendation has a repository/revision mismatch |
| `ambiguous` | A target ID resolves to several records, or the linked evidence reports conflicting results |
| `no_execution_evidence` | No explicit relationship and no authoritative identifier match |

## 6. Traceability rules

- Association uses **exact identifiers only**. Check names, file names, paths, and similarity are never used. A recommendation for `tests/unit-tests.py` is *not* associated with a passing `unit-tests` check (this is tested).
- A file-level test execution never covers a test-case recommendation, because a file run does not prove a specific case ran. It does cover a file-scope recommendation.
- A link that names a recommendation but carries a different `test_case_id`/`test_file_id` is treated as `unresolved`.
- Links that match no supplied recommendation are reported as `orphan_relationship`.
- Traces contain **no** score, priority, label, or confidence. Phase 5.6 objects are only read, and their order is preserved.

## 7. Evidence completeness and issues

Each issue has a deterministic `issue_id`, a `code`, a subject (`envelope`, `check`, `configuration`, `check_execution`, `test_execution`, `recommendation`, `relationship`), a `subject_reference`, and related references.

Codes: `provider_not_configured`, `provider_unavailable`, `provider_failed`, `incomplete_provider_response`, `missing_result`, `pending_result`, `required_check_not_observed`, `requirement_configuration_missing`, `unknown_requirement`, `duplicate_check_identity`, `conflicting_results`, `repository_mismatch`, `revision_mismatch`, `missing_revision`, `missing_execution_identifier`, `missing_source_identity`, `recommendations_unavailable`, `recommendation_without_execution_evidence`, `ambiguous_recommendation_relationship`, `unresolved_relationship`, `orphan_relationship`.

- **Duplicates**: every record is kept, and each gets its own assessment. Records that share a `check_id` raise `duplicate_check_identity`. If their results differ, `conflicting_results` is raised as well. Different `check_id`s with the same name, workflow, and revision but different results (re-runs) raise `conflicting_results`, and no winner is chosen. If the upstream provider already collapsed duplicates (`duplicate_checks_collapsed > 0`), that is reported as a limitation because the discarded records cannot be recovered.
- **Expected but not observed**: required check names, and checks with a configuration record, that have no observed record get a synthesized assessment (`synthesized_from_configuration=true`). It shows result `missing`, or `unavailable` when the provider is unavailable, failed, or not configured, and execution `unknown`.
- `evidence_completeness`:
  - `unavailable`: the provider is unavailable, failed, or not configured, and no checks exist;
  - `complete`: the provider is available and there are zero issues;
  - otherwise `partial`.

  This describes the *evidence collection*, not the result. A failed required check with otherwise complete evidence is `complete`.
- `summary` has per-dimension counts only: observed result, requirement, configuration, execution, traceability status, and issue code. There is deliberately **no combined score**.

## 8. Repository and revision validation

Each check, envelope, recommendation result, recommendation, link, and test-execution record is compared with the request's `repository_id` and `revision`:

- `matched`;
- `repository_mismatch`;
- `revision_mismatch`, which also covers checks the provider flagged as stale;
- `revision_missing` on the record.

Supplementary records (configuration, check execution, link) may leave out `revision` to make a repository-wide statement. When they *do* name a different revision or repository, they are reported and **not applied**. Mismatched evidence is never reported as covered.

## 9. Mock provider behaviour

The fixtures build `ContinuousIntegrationValidationResult` objects directly, **without** the Phase 5.5.3 mock's `normalize_checks`, so that duplicate and conflicting records survive. The Phase 5.5.3 mock provider is unchanged, and Module 10 also runs against it (see the DI test and the upstream-collapse test).

Scenarios covered:

- required/optional passed and failed;
- pending, cancelled, skipped, missing;
- unavailable provider, failing provider, partial or empty collection;
- duplicate identity, with the same result and with conflicting results;
- re-run conflict;
- repository mismatch, revision mismatch, missing revision;
- a recommendation that was executed, one that was configured but not executed, one with no evidence, and one with an ambiguous relationship;
- recommendations whose linked evidence has a repository or revision mismatch;
- a recommendation linked to a pending check.

Nothing connects to GitHub or any CI service.

## 10. Test scenarios and results

The focused suite is `tests/unit/change_intelligence/test_module10_validation_ci_evidence.py`, with **51 tests, all passing**. It covers every required scenario:

- all result statuses;
- required, optional, and unknown requirement;
- configured vs executed, and executed vs observed;
- explicit traceability, missing evidence, and ambiguous relationships;
- duplicates and conflicts;
- unavailable, failed, and incomplete providers, and missing results;
- repository and revision mismatches;
- deterministic repeated execution, including reversed input order;
- provenance preservation;
- no inference from names or file names, and no coverage inferred from passing checks;
- no mutation of Phase 5.6 recommendations;
- no change to the Phase 5.5 CI risk output for the same evidence.

Boundary tests check:

- the service reuses supplied evidence without calling the provider;
- PR and revision fetch paths, and fetch disabled;
- pipeline-result input;
- DI defaults;
- that no HTTP route exists;
- a static scan showing no subprocess, network, `exec`/`eval`, or LLM imports in Module 10 sources;
- contract validation.

Regression runs (local `.venv`, Python 3.12.4):

| Group | Result |
|---|---|
| Module 10 | 51 passed |
| Phase 5.5 Risk Assessment | 79 passed |
| Phase 5.6.1–5.6.7 Test Recommendation | 141 passed |
| Phase 5.4 Impact Analysis | 18 passed |
| Phase 5.3 Dependency Extraction / Graph | 24 passed |
| Full Change Intelligence, PostgreSQL deselected | 386 passed |
| PostgreSQL (Phase 3.1 / 3.2) | 3 passed, 1 failed, 7 errors: the existing environment issue (system `alembic` cannot import `psycopg`). Identical to the result before Module 10 |

## 11. Security and execution boundaries

Module 10 does not:

- execute repository code or tests;
- trigger CI or GitHub Actions;
- make live GitHub or CI calls;
- use an LLM;
- generate test files;
- install packages;
- retry or rerun checks.

It reads only from the injected `ContinuousIntegrationProvider`, which is a mock by default.

## 12. Known limitations

- Only mock and fixture evidence exists. There is no live GitHub Checks adapter and no test-report (for example, JUnit) ingestion. `TestExecutionRecord`, `CheckExecutionRecord`, `CheckConfigurationRecord`, and `RecommendationValidationLink` are contracts that a future authoritative source must populate.
- Treating `passed`/`failed` provider conclusions as "executed" relies on the provider reporting those conclusions only for completed runs.
- Matching configuration records by exact check name follows how required-check lists are keyed. It is never similarity-based, but it does assume that check names are unique within a repository's configuration.
- Synthesized required checks use `requirement_provenance=configured_list`, because the Phase 5.5.3 envelope does not say whether `required_check_names` came from branch protection or a configured list.
- Phase 5.5.3 checks carry no provider/source system, so `provider` holds the injected provider's class name, or `supplied_ci_validation` when the caller passed the evidence in.

## 13. Distinction from Phase 5.5 Risk Assessment

Phase 5.5.3's `CiValidationEvaluator` turns CI statuses into **risk points** for the CI dimension of the risk score. Module 10 does not import, call, or reimplement that scoring. It reports evidence per dimension and has no score. Running Module 10 on the same `ContinuousIntegrationValidationResult` leaves both that input and the Phase 5.5 evaluator's output unchanged (this is tested). Risk thresholds, weights, and classifications are unchanged.

## 14. Scope confirmation

- Module 11 (Readiness & Decision Engine) was **not** started. There is no readiness aggregation, merge blocking, or deployment decision.
- No Risk Assessment or Test Recommendation behaviour changed.
- No persistence, migration, frontend, or public HTTP route was added.
- Engineering Productivity was not modified.
