# Post-migration database verification

Verification date: 2026-10-30. The session was read-only (`default_transaction_read_only = on`). Catalog metadata was compared with the 17 SQLAlchemy models. No rows were changed, no migration was run, and no table or constraint was altered. Credentials and business records were not read.

| Item | Live value |
|---|---|
| Database | `neondb` |
| PostgreSQL | 18.6 (4e5fd08) |
| Schema | `public` |
| Alembic revision | `eng001_0002` (one row) |
| Tables in `public` | 18 |
| Application tables | 17 |
| Model comparison | No column, type, or nullability differences |

## Result

**PASS.** The live schema matches `eng001_0002` and the current models.

## Table verification

All 17 application tables are present. `alembic_version` is the eighteenth table. No unexpected application table is present. `deployment_metrics`, `incident_pr_link`, `build`, and `deployment` are absent, as in the models.

| Table | Present |
|---|---|
| `repository` | Yes |
| `branch` | Yes |
| `commit` | Yes |
| `pull_request` | Yes |
| `pr_changed_file` | Yes |
| `pr_review` | Yes |
| `task_pr_link` | Yes |
| `commit_pr_link` | Yes |
| `code_component` | Yes |
| `component_dependency` | Yes |
| `pr_metrics` | Yes |
| `review_metrics` | Yes |
| `change_analysis` | Yes |
| `change_finding` | Yes |
| `expected_change_scope` | Yes |
| `actual_change_scope` | Yes |
| `scope_finding` | Yes |
| `alembic_version` | Yes |

## Primary key verification

Each application table has one primary key, named `pk_<table>`, on the model primary-key column. `alembic_version` uses `alembic_version_pkc` on `version_num`.

| Table | Primary key |
|---|---|
| `repository` | `repository_id` |
| `branch` | `branch_id` |
| `commit` | `commit_id` |
| `pull_request` | `pr_id` |
| `pr_changed_file` | `pr_file_id` |
| `pr_review` | `review_id` |
| `task_pr_link` | `link_id` |
| `commit_pr_link` | `link_id` |
| `code_component` | `component_id` |
| `component_dependency` | `dependency_id` |
| `pr_metrics` | `pr_metric_id` |
| `review_metrics` | `review_metric_id` |
| `change_analysis` | `analysis_id` |
| `change_finding` | `finding_id` |
| `expected_change_scope` | `scope_id` |
| `actual_change_scope` | `actual_scope_id` |
| `scope_finding` | `scope_finding_id` |

## Foreign key verification

Twenty foreign keys are present. Each definition is `FOREIGN KEY` with no `ON DELETE` and no `ON UPDATE`, which is PostgreSQL `NO ACTION` and matches the models.

| Constraint | Columns | References |
|---|---|---|
| `fk_branch_repository_id` | `branch.repository_id` | `repository.repository_id` |
| `fk_code_component_repository_id` | `code_component.repository_id` | `repository.repository_id` |
| `fk_commit_repository_id` | `commit.repository_id` | `repository.repository_id` |
| `fk_commit_branch_id` | `commit.branch_id` | `branch.branch_id` |
| `fk_component_dependency_component_id` | `component_dependency.component_id` | `code_component.component_id` |
| `fk_component_dependency_depends_on_component_id` | `component_dependency.depends_on_component_id` | `code_component.component_id` |
| `fk_pull_request_repository_id` | `pull_request.repository_id` | `repository.repository_id` |
| `fk_actual_change_scope_pr_id` | `actual_change_scope.pr_id` | `pull_request.pr_id` |
| `fk_change_analysis_pr_id` | `change_analysis.pr_id` | `pull_request.pr_id` |
| `fk_commit_pr_link_commit_id` | `commit_pr_link.commit_id` | `commit.commit_id` |
| `fk_commit_pr_link_pr_id` | `commit_pr_link.pr_id` | `pull_request.pr_id` |
| `fk_expected_change_scope_pr_id` | `expected_change_scope.pr_id` | `pull_request.pr_id` |
| `fk_pr_changed_file_pr_id` | `pr_changed_file.pr_id` | `pull_request.pr_id` |
| `fk_pr_metrics_pr_id` | `pr_metrics.pr_id` | `pull_request.pr_id` |
| `fk_pr_review_pr_id` | `pr_review.pr_id` | `pull_request.pr_id` |
| `fk_review_metrics_pr_id` | `review_metrics.pr_id` | `pull_request.pr_id` |
| `fk_task_pr_link_pr_id` | `task_pr_link.pr_id` | `pull_request.pr_id` |
| `fk_change_finding_analysis_id` | `change_finding.analysis_id` | `change_analysis.analysis_id` |
| `fk_change_finding_component_id` | `change_finding.component_id` | `code_component.component_id` |
| `fk_scope_finding_actual_scope_id` | `scope_finding.actual_scope_id` | `actual_change_scope.actual_scope_id` |

`task_pr_link.task_id` is `NOT NULL` and has no foreign key. `pull_request.created_by`, `pull_request.merged_by`, `pr_review.reviewer_id`, `review_metrics.reviewer_id`, and `task_pr_link.created_by` are UUIDs with no foreign key.

## Index verification

`public` has 23 indexes. All are unique btree indexes. Eighteen back primary keys, including `alembic_version_pkc`. Five back the scoped unique constraints below. There is no non-unique secondary index. That matches the models and `eng001_0002`, which do not declare extra indexes.

PostgreSQL 18 also records `NOT NULL` as named constraints such as `repository_repository_id_not_null`. Those are the column nullability rules, not additional check constraints. No `CHECK` constraint is present.

## Five scoped unique constraints

All five constraints from `eng001_0002` are present. The replaced global keys `uq_repository_full_name` and `uq_commit_sha` are absent.

| Name | Definition |
|---|---|
| `uq_repository_org_provider_external` | `UNIQUE (organization_id, provider, provider_repository_id)` |
| `uq_repository_org_full_name` | `UNIQUE (organization_id, full_name)` |
| `uq_commit_repository_sha` | `UNIQUE (repository_id, sha)` |
| `uq_pull_request_repository_provider_pr` | `UNIQUE (repository_id, provider_pull_request_id)` |
| `uq_pr_review_pr_provider_review` | `UNIQUE (pr_id, provider_review_id)` |

## Model-to-database comparison

Every model column is present with the expected type and nullability. No extra application column was found.

Confirmed type groups:

| Model type | Live PostgreSQL type |
|---|---|
| UUID primary and foreign keys | `uuid` |
| `String(n)` | `varchar(n)` |
| `Text` | `text` |
| `Boolean` | `boolean` |
| `Integer` | `integer` |
| `Numeric(5, 2)` on `expansion_percentage` | `numeric(5,2)` |
| `JSON` on `commit.parent_shas` | `json` |
| Provider event timestamps | `timestamptz` |
| Bookkeeping `created_at` and `updated_at` | `timestamp` without time zone |

Provider timestamps confirmed as `timestamptz`: `repository.provider_created_at`, `repository.provider_updated_at`, `branch.provider_updated_at`, `commit.authored_at`, `commit.committed_at`, `pull_request.provider_created_at`, `pull_request.provider_updated_at`, `pull_request.closed_at`, `pull_request.merged_at`, and `pr_review.submitted_at`.

No discrepancy was found between the live database, `eng001_0002`, and the SQLAlchemy models. The open CT-03 and Team 1 identifier decisions recorded in the canonical-model audit remain product decisions. They are not differences between this database and the migrations that were applied.
