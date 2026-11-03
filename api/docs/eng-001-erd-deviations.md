# ENG-001 ERD deviations

The Team 3 ER diagram is the source for table and column names. These are the places where the diagram is ambiguous, inconsistent, or overridden by ownership rules.

## Ownership overrides

The diagram marks these columns with an FK badge. They are stored as plain columns because the referenced tables are not owned by Team 3.

- `task_pr_link.task_id` references a Team 2 task.
- `pull_request.created_by`, `pull_request.merged_by`, `pr_review.reviewer_id`, `review_metrics.reviewer_id`, and `task_pr_link.created_by` reference employees (Team 1 notes). They stay UUID columns with no foreign key.
- `change_analysis.analyzed_by` is `VARCHAR(50)` on the diagram, not a UUID, and it has no FK badge. It is stored as a string. The Team 1 note lists `created_by`, `reviewer_id`, and `deployed_by` only.

`deployment_metrics` and `incident_pr_link` are on the diagram and are not created. Deployment events and incident/RCA ownership are not confirmed. `build` and `deployment` placeholder modules are unchanged and are not tables.

## Relationships drawn without a foreign-key column

- `expected_change_scope` is drawn 1-to-N to `actual_change_scope`, but `actual_change_scope` has no `scope_id` column. Both tables reference `pull_request` through `pr_id`. No `expected_scope_id` column was added.
- `task_pr_link` is drawn 1-to-N to `commit_pr_link`, but `commit_pr_link` has only `commit_id` and `pr_id`. No `task_pr_link_id` column was added.
- `pull_request.source_branch` and `pull_request.target_branch` are strings. They are not foreign keys to `branch`.
- `branch.last_commit_sha` is a string. It is not a foreign key to `commit.sha`.
- `commit` has both `repository_id` and `branch_id`. The diagram does not require those two parents to agree, so no check constraint was added.

## Uniqueness conflict

The ERD draws `commit.sha` as globally unique and `repository.full_name` as globally unique. That cannot represent the same repository or commit in two organizations, or the same Git object in two repositories. `eng001_0002` replaces those keys:

- `uq_repository_org_provider_external` on `(organization_id, provider, provider_repository_id)`
- `uq_repository_org_full_name` on `(organization_id, full_name)`
- `uq_commit_repository_sha` on `(repository_id, sha)`

`repository.name` is still not unique. `eng001_0005` makes a non-null branch name unique inside one repository and a non-null changed-file path unique inside one pull request. Null names and null paths are not deduplicated. `commit.branch_id` is nullable. It is an optional pointer, not exclusive membership: `commit_branch` can attach one commit to many branches, and `commit_id` is not unique in that table. `commit_pr_link` is unique on `(commit_id, pr_id)`. `pr_metrics.pr_id` is indexed and is not unique, because a single metrics row per pull request was not decided.

## Nullability

The legend defines NOT NULL and NULL, and no column uses those markers. Applied rule:

- Primary keys are required.
- Foreign keys that point at a Team 3 parent are required, except `change_finding.component_id` and `commit.branch_id`. The drawn 1-to-N is from `change_analysis` to `change_finding`. `component_id` is an additional link and is nullable. `commit.branch_id` is nullable because a commit delivery may not name a branch, and one commit can be contained by more than one branch.
- `task_pr_link.task_id` is required because the row is a task link. It is still not a foreign key.
- Every other non-key column from the ERD is nullable, including employee identifiers, timestamps, and `pr_metrics` integers.
- Phase 1 requires `contributor_identity.organization_id` and `provider`, and the receipt key columns `organization_id`, `connection_id`, `delivery_id`, `fingerprint`, `entity_type`, `operation`, and `status`. `employee_id` stays nullable.

## Types and defaults the diagram does not specify

- ERD bookkeeping columns named `created_at` and `updated_at` remain `TIMESTAMP` without time zone.
- `commit.committed_at`, `pull_request.merged_at`, and `pr_review.submitted_at` are timezone-aware. Existing naive values are converted with `AT TIME ZONE 'UTC'` on PostgreSQL.
- Provider observation columns added for CT-03 (`provider_created_at`, `provider_updated_at`, `authored_at`, and `closed_at`) are also timezone-aware and nullable.
- Primary keys are UUIDs generated in the application with `uuid4`. The diagram does not define a database default.
- `pr_metrics.time_to_first_review` and `pr_metrics.time_to_merge` are integers with no unit. `review_metrics.review_time_minutes` is the only duration column whose unit is in the name.
- `actual_change_scope.expansion_percentage` is `DECIMAL(5,2)`. No range check was added.
- `expected_change_scope.components`, `expected_change_scope.files`, `actual_change_scope.components`, and `actual_change_scope.files` are text, not arrays.
- `commit.parent_shas` is JSON, so an empty list can represent a root commit without a PostgreSQL array.

## CT-03 columns added without backfill

`eng001_0002` adds organization scope, provider ids, and the accepted CT-03 fields as nullable columns. It does not invent values for existing rows and does not set those columns to `NOT NULL`. GitHub user ids are separate strings (`author_external_id`, `reviewer_external_id`, `author_provider_user_id`, and the committer provider id). They are not stored in the Team 1 UUID columns.

`pr_changed_file.patch_availability` is a nullable string. Patch text is still not a column, so patch content stays optional and is not stored. There is no `deleted_at` column and no delete rule. String widths on identifier columns follow existing model widths. They are not CT-03 length limits, and there are no enum check constraints.

## Phase 1 additions after eng001_0002

`eng001_0003` through `eng001_0007` are linear. `eng001_0005` does not use `contributor_identity`, but Alembic keeps one head by placing it after `eng001_0004`. `eng001_0006` follows `eng001_0005` for the same reason. The receipt's `organization_id` is a UUID, so it still depends on `eng001_0003`.

- `repository.organization_id` is a nullable UUID. It is Team 1's organization id and it is not a foreign key. The PostgreSQL migration casts canonical UUID text and aborts when a value is not a UUID. It does not rewrite or delete rows.
- `contributor_identity` stores `organization_id`, optional `employee_id`, optional `department_id`, and optional `team_id` as UUIDs with no foreign key into Team 1. A null `employee_id` is an unmapped GitHub contributor. Provider user id and `github_login` stay strings. Uniqueness is `(organization_id, provider, provider_user_id)` when the provider user id is present.
- Commit, pull request, and review can point at `contributor_identity`. `created_by`, `merged_by`, and `reviewer_id` remain separate employee UUID columns.
- `ingestion_receipt` is unique on `(organization_id, connection_id, delivery_id)`. `canonical_id` is not a foreign key. The same delivery and fingerprint is one row. A different fingerprint for that key is a conflict and does not replace the stored fingerprint.
- `last_applied_source_revision` is nullable text on the six engineering entities. `ingestion_receipt.source_revision` stores the envelope value. Neither column is an ordering key.
- `project_id` is not stored. `task_pr_link.task_id` remains an optional link row, not a column on `pull_request`.
- Secondary indexes cover foreign keys that are not already the first column of a unique index.

ERD names are unchanged: `url`, `description`, `file_path`, `comments`, and `last_commit_sha`.
