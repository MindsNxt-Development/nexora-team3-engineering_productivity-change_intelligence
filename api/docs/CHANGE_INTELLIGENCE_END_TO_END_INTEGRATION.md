# Change Intelligence — End-to-end integration

This document describes the internal acceptance pipeline that runs Modules 1–12 for one pull request. It has no public HTTP route, no live GitHub calls, and no LLM. It does not approve, merge, deploy, or execute tests.

## Pipeline

`AcceptancePipelineService` in `services/acceptance_pipeline.py` calls the existing services in this order:

1. `ChangeIntelligenceService.get_context` — Modules 1–3.
2. `ChangeAnalysisService.analyze_pull_request` — Modules 4–6 in one result.
3. `RepositoryImpactService.analyze` — Module 7.
4. `ChangeRiskAssessmentService.assess` — Module 8. This service recomputes impact through its own contract, using the same snapshot provider. The pipeline does not replace that call with a second implementation.
5. `TestRecommendationPipelineService.run` — Module 9, with `run_missing_stages=True` so discovery through reliability run. This is the existing test-pipeline contract. Module 12 does not have that switch.
6. `ValidationEvidenceService.assess` — Module 10, using the test-pipeline result and the CI provider. Test execution records are not created by the pipeline.
7. `ReadinessDecisionService.decide` — Module 11, with `run_missing_stages=False` and the results already produced.
8. `AnalysisReportService.record` — Module 12. It stores those results. It does not run a missing stage.

`create_acceptance_pipeline` builds this graph for the checkout fixture. It is not registered on the FastAPI router.

The requested `base_revision` is the comparison base passed to impact, risk, tests, validation, readiness, and the report. `base_branch.commit_sha` is the base branch tip. The pipeline does not copy that tip into `base_revision`.

## Coherent fixture

`providers/e2e_checkout_fixture.py` is a separate provider bundle. It does not modify the existing mock repositories.

| Identity | Value |
|---|---|
| Organization | `team1:org:shopcore` |
| Repository | `github:repository:shopcore-checkout` (`shopcore/checkout`) |
| Pull request | `github:pull_request:shopcore-checkout:88`, number 88 |
| Task | `team2:task:checkout-inventory-reservation` |
| Base revision | forty `1` characters |
| Head revision | forty `2` characters |
| Alternate head | forty `3` characters |
| Base branch tip | forty `4` characters |

The pull request carries an explicit task reference, and Team 2 returns the same task. The pipeline does not infer the task from a filename or an employee. The PR creator (`checkout-owner`), commit author (`inventory-author`), contributor (`order-reviewer`), and task assignee (`team1:employee:assignee-mina`) are different people. The task creator is `team1:employee:creator-ravi`.

Head source contains `shopcore/checkout.py`, `shopcore/inventory.py`, and `shopcore/orders.py`. Checkout imports inventory, and inventory imports orders. Checkout also imports `shopcore.missing_gateway`, which is not in the snapshot. That import stays unresolved and impact coverage stays incomplete. `tests/test_checkout.py` is present unless a scenario removes it. CI records `checkout-tests` as required and `lint` as optional. No test execution records are supplied. One explicit historical CI event is supplied unless a scenario turns history off.

## Failure handling

Each stage is recorded as `completed`, `failed`, `blocked`, `not_executed`, or `not_supplied`. These values are not identity statuses.

A provider exception is `failed`, with the exception type and message. `code_change` is `blocked` when context failed, because it reads that context. Impact, risk, tests, and validation do not require the pull-request bundle, so they still run. Their results are not replaced with an empty success. Readiness receives only results that completed. Module 12 stores the execution records in the snapshot, and those records are part of `content_hash`.

An identity mismatch is separate. The stage can be `completed` and still have `identity_status` of `repository_mismatch`, `pull_request_mismatch`, `revision_mismatch`, or `revision_unverifiable`. Only `matched` sets `evidence_accepted`. Modules 4–6 have no revision field, so that stage remains `revision_unverifiable` and a report that includes it is `incomplete`.

## Report and history

The snapshot contains ten sections copied from the supplied results: PR overview, task understanding, code change and scope, impact, risk, test recommendations, validation, readiness, blockers and missing evidence, and provenance. The service derives them after the identity check unless the caller supplies `report_sections`. Supplied or derived sections are hashed. `generated_at`, `analyzed_at`, `requested_at`, `created_at`, `updated_at`, `resolved_at`, and `retrieved_at` are removed before hashing.

The same repository, pull request, task, and revisions produce the same `analysis_id`. The same hashed content returns the stored snapshot and its original `generated_at`. Changed sections or changed evidence produce a new snapshot. Existing rows are not updated. Phase 4 analysis ids used by this flow are a hash of repository, pull request, task, and status, so a retry does not look like new code-change evidence. Calls that do not pass those parts still receive a unique id.

`list_snapshots` filters by repository and, optionally, pull-request number. Task id and readiness status filters are not supported.

Comparison across two heads sets `revision_changed`. Stage digest differences set `evidence_changed`, and readiness or risk differences set `readiness_changed` and `risk_changed`. A revision change does not clear those flags.

## Acceptance outcomes

The suite is `tests/unit/change_intelligence/test_e2e_acceptance.py`. It uses the in-memory snapshot store. PostgreSQL immutability remains in the existing Module 12 test against `nexora_ci_m12_test`.

| Scenario | Observed result |
|---|---|
| 1. Coherent PR | All stages complete. Context, impact, risk, tests, validation, and readiness match the requested identity. Code change is `revision_unverifiable`, so completeness is `incomplete`. Readiness is `conditionally_ready`, with `claims_production_safety` and `performs_automatic_actions` false. Two test recommendations are produced. None are marked covered. |
| 2. Missing mapping | Task association stays unresolved. `task_id` is null. Readiness is `insufficient_evidence`, with missing categories `task_mapping_unavailable` and `scope_without_confirmed_task`. |
| 3. Repository mismatch | The impact result is kept and marked `repository_mismatch`. It is not accepted. Readiness provenance for impact is `repository_mismatch`. |
| 4. PR mismatch | Impact is marked `pull_request_mismatch`. The report pull-request number stays 88. The original impact id remains on the stage. |
| 5. Head revision mismatch | Impact head is the older revision. Identity is `revision_mismatch`. The report head stays the requested head. |
| 6. Missing revision | Risk allows an absent head. Identity is `revision_unverifiable`. The stage still completed. Impact cannot represent a missing revision because its schema requires both revisions. |
| 7. Incomplete graph | `shopcore.missing_gateway` is an unresolved edge with no target node. Coverage is incomplete. |
| 8. No tests | Discovery returns no test cases and no recommendations. Pipeline status is `partial`. Readiness is `insufficient_evidence` because reliability is insufficient. That is not treated as executed tests. |
| 9. Recommendations without execution | Two recommendations are present. Every validation trace has `covered` false. |
| 10. Failed required check | `checkout-tests` is failed. Readiness is `not_ready` with blocker `required_check_failed`. |
| 11. Insufficient risk evidence | CI and historical dimensions are unscored and their scores are null. Readiness is `insufficient_evidence`. |
| 12. Retry and history | The same run returns the original snapshot and `generated_at`. A failed required check creates a new snapshot. A changed report section changes `content_hash` and leaves the original snapshot unchanged. `update` raises `ci_report_snapshot_immutable`. |
| 13. Revision comparison | Alternate head sets `revision_changed`, `evidence_changed`, `risk_changed`, and `readiness_changed`. |
| 14. Failed upstream stage | Context is `failed` with `ProviderError`. Code change is `blocked` by context. No context or code-change result is stored. Impact still runs. The failure reason is on the snapshot execution record. |

## Known limitations

- Report completeness cannot be `complete` while the code-change stage is included, because that contract has no revision.
- Module 8 recomputes impact instead of accepting the pipeline's impact object.
- History cannot be filtered by task id or readiness status.
- The acceptance suite does not execute recommended tests and does not call GitHub.
- `test_phase31_postgres.py` and `test_phase32_postgres_projection.py` target the developer database `nexora_ci` and are not part of this run.
