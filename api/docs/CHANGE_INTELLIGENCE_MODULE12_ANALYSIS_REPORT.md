# Change Intelligence — Module 12: Analysis Report Snapshots

Module 12 stores an immutable snapshot of a logical analysis. It consumes precomputed Module 1–11 results. It does not execute missing upstream stages, and it has no public HTTP route.

The approved Phase A decisions are:

1. Snapshot immutability is enforced in the application and by a PostgreSQL trigger that blocks `UPDATE` and `DELETE`.
2. PostgreSQL integration tests use `nexora_ci_m12_test`. The connection target is verified before create, migrate, and drop. The developer database `nexora_ci` is never a target.
3. The report service records only results the caller already computed.
4. Module 12 stays internal. No route was added.

## Phase C — Canonical serialization and identity

`canonical_json` in `analysis/report_identity.py` encodes a value with:

- object keys sorted lexicographically;
- array order preserved;
- JSON strings, integers, booleans, null, and finite floats;
- no insignificant whitespace (`separators=(",", ":")`);
- UTF-8 output (`ensure_ascii=False`);
- rejection of a `generated_at` key at any depth.

`analysis_id` is `cia:` plus the first 40 hex characters of SHA-256 over the canonical JSON of this object. Every key is always present:

| Key | Source |
|---|---|
| `schema_version` | `"12.0"` |
| `repository_id` | request |
| `pull_request_id` | request, or null |
| `pull_request_number` | request, or null |
| `base_revision` | request |
| `head_revision` | request |
| `task_id` | request, or null |

`generated_at`, stage evidence, and `content_hash` are not inputs.

`content_hash` is the full SHA-256 hex digest of this object:

| Key | Value |
|---|---|
| `schema_version` | `"12.0"` |
| `identity` | the exact `analysis_id` object |
| `stages` | the seven stage records below, in this order |
| `report_sections` | persisted report sections, in report order |
| `stage_executions` | persisted execution records |

`report_sections` and `stage_executions` are part of `content_hash`. A change to either one changes the hash and stores a new snapshot. They are not part of `analysis_id`. `generated_at` remains excluded.

Each stage record has `module`, `name`, `present`, `result_id`, `schema_version`, `status`, `identity_status`, and `evidence_digest`. Execution status is stored beside the stage, not in `identity_status`.

| Module | Name | Supplied contract |
|---|---|---|
| `1-3` | `context` | `AnalysisContext` |
| `4-6` | `code_change` | `CodeChangeAnalysisResponse` |
| `7` | `impact` | `UnifiedImpactAnalysisResult` |
| `8` | `risk` | `ChangeRiskAssessment` |
| `9` | `tests` | `TestRecommendationPipelineResult` |
| `10` | `validation` | `ValidationEvidenceResult` |
| `11` | `readiness` | `ReadinessDecisionResult` |

A missing stage is `present: false`, `identity_status: "not_supplied"`, and null for the other evidence fields. A supplied stage's `evidence_digest` is SHA-256 of the canonical JSON of `model_dump(mode="json")` after removing `generated_at`, `analyzed_at`, `requested_at`, `created_at`, `updated_at`, `resolved_at`, and `retrieved_at` at every depth. `result_id` is the first present value among `result_id`, `analysis_id`, `assessment_id`, and `decision_id`.

When the request omits `report_sections`, the service copies facts from the supplied results into ten sections: PR overview, task understanding, code change and scope, impact, risk, test recommendations, validation, readiness, blockers and missing evidence, and provenance. A caller-supplied section list is stored and hashed instead. `stage_executions` uses `completed`, `failed`, `blocked`, `not_executed`, or `not_supplied`. A completed stage can still be rejected by identity. History listing filters by repository and, optionally, pull-request number. It does not filter by task id or readiness status.

Identity is checked before a supplied result can count as evidence for the requested analysis. Repository and pull-request mismatches are reported as `repository_mismatch` or `pull_request_mismatch`. Revision checks use each contract's own fields:

| Stage | Revision rule |
|---|---|
| Context (1–3) | Compare `head_branch.commit_sha` with the requested head. `base_branch.commit_sha` is a branch tip and is not compared. |
| Code change (4–6) | The contract has no revision. The stage is `revision_unverifiable`. |
| Impact (7) and readiness (11) | Compare `base_revision` and `head_revision`. A missing required revision is `revision_unverifiable`. A present difference is `revision_mismatch`. |
| Risk (8) | Compare `head_revision` and, when present, `base_revision`. A missing head is `revision_unverifiable`, not `matched`. |
| Tests (9) and validation (10) | Compare `revision` with the requested head. Compare `base_revision` only when the result provides it. |

Any identity status other than `matched` sets the stage `status` to `identity_mismatch`, `section_status` to the specific identity status, and `evidence_accepted` to false. The supplied result and its digest are still stored. Report `completeness` is `complete` only when every stage is present and accepted, `partial` when every supplied stage is accepted but some are absent, `incomplete` when any supplied stage is not accepted, and `unavailable` when nothing was supplied.

`snapshot_id` is `cis:` plus the first 40 hex characters of SHA-256 over `analysis_id`, a newline, and `content_hash`. It does not include `generated_at`.

## Idempotency

`AnalysisReportService.record` looks up `(analysis_id, content_hash)` before insert. A retry whose only difference is `generated_at` returns the stored snapshot, including the original `generated_at`. A unique constraint on `(analysis_id, content_hash)` makes a concurrent insert resolve to that same row.

A new repository, pull request, task, or revision changes `analysis_id` and produces a new snapshot. Changed upstream evidence changes `content_hash` and produces a new snapshot of the same `analysis_id`. Both snapshots are retained.

`generated_at` is stored on the snapshot and in `report_json` as report metadata. It is not part of either hash.

## Phase D — Report service

`AnalysisReportService` takes a snapshot store and nothing else. `AnalysisReportRequest` has no `run_missing_stages` field. There is no FastAPI dependency that builds upstream services for Module 12, and `create_analysis_report_service` does not construct them.

## Phase E — Application immutability

`InMemoryAnalysisReportStore` and `PostgresAnalysisReportStore` implement get, identity lookup, insert, and list. Their `update` and `delete` methods raise `ci_report_snapshot_immutable`.

`CIAnalysisReportSnapshotRow` registers SQLAlchemy `before_update` and `before_delete` listeners that raise the same error. Insert remains allowed.

## Phase F — PostgreSQL trigger and downgrade scope

Revision `20260305_0002` revises `20260304_0001`. It creates `ci_analysis_report_snapshots`, its indexes, function `ci_m12_reject_snapshot_mutation`, and trigger `ci_m12_snapshots_immutable`. The trigger fires `BEFORE UPDATE OR DELETE` and raises SQLSTATE `55000`.

Downgrade of this revision drops that trigger, that function, the Module 12 indexes, and `ci_analysis_report_snapshots`. It does not drop `ci_mapping_reviews`, `ci_mapping_overrides`, or `ci_mapping_history`. The Phase 3.1 migration is unchanged. Engineering Productivity persistence is unchanged.

## Phase G — Pagination and comparison

`list_snapshots` requires `repository_id` and may filter by `pull_request_number`. `limit` must be from 1 to 100 (default 20). `offset` must be zero or greater. Rows are ordered by `generated_at` descending and `snapshot_id` ascending.

`compare` loads two snapshots and refuses the comparison when `repository_id`, `pull_request_id`, `pull_request_number`, or `task_id` differ. For the same subject:

| Flag | Meaning |
|---|---|
| `revision_changed` | `base_revision` or `head_revision` differs |
| `content_differs` | `content_hash` differs |
| `analysis_changed` | `content_differs` and not `revision_changed` |
| `unchanged` | revisions and content hash are the same |
| `evidence_changed` | `changed_stages` is not empty |
| `readiness_changed` | the readiness stage is in `changed_stages` |
| `risk_changed` | the risk stage is in `changed_stages` |

`evidence_changed`, `readiness_changed`, and `risk_changed` come from `changed_stages`, not from `content_hash`. A revision change can therefore be true together with an evidence change. `analysis_changed` stays false when the revisions differ. `changed_stages` lists stages whose presence, status, identity status, or evidence digest differs. The comparison `summary` names the revision difference and the changed stages, including readiness and risk, when both occur. If the content hash differs and no stage changed, the summary says the persisted report content differs.

## Phase H — Tests

`test_module12_analysis_report.py` covers the canonical payload, idempotent retry, new evidence, revision identity, mismatch recording, the absent execution switch, pagination, comparison, application immutability, the lack of a public route, downgrade text, and rejection of a `nexora_ci` URL.

`test_module12_postgres.py` connects to maintenance database `postgres` and checks `current_database()`. If `nexora_ci_m12_test` already exists, the test stops and does not create, reuse, migrate, or drop it. Otherwise it creates that database, sets an ownership flag only after `CREATE DATABASE` succeeds, and checks `current_database()` again before migration and before raw `UPDATE` and `DELETE`. Downgrade `-1` removes the Module 12 table, trigger, and function and leaves the mapping-review tables. `DROP DATABASE` runs only when the ownership flag is set, the maintenance connection is `postgres`, and the name is `nexora_ci_m12_test`. A failed migration still drops only the database created by that run. The developer database `nexora_ci` is not a connection target.
