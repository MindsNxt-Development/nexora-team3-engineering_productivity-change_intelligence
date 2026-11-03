# CT-03 canonical field mapping

CT-03 version 0.1 is a draft wire contract. Requirements for the GitHub engineering handoff are approved. The endpoint, authentication, required-field nullability, deletion, and stale-revision rules are not approved. This document maps that draft onto the current Team 3 models after `eng001_0002`. It does not define an ingestion API or fill in missing values.

Canonical primary keys are application-generated UUIDs. They are the Team 3 ids returned to Team 5 when a delivery is later accepted. They are not GitHub ids.

Storage widths on `String` columns are existing model widths. They are not CT-03 length limits. Enum values are stored as strings. There are no check constraints.

## Status words

| Status | Meaning |
|---|---|
| Mapped | The draft value has a current column. The names may differ. |
| Resolved through parent | The value is not copied onto this row. It is reached through a foreign key that already exists. |
| Not stored | No current column holds this value. |
| Team 1 column | An existing UUID for an employee. It must not be used for a GitHub user id. |

## Relationships

| Relationship | Constraint |
|---|---|
| `repository` 1–N `branch` | `branch.repository_id` is required and references `repository.repository_id`. |
| `repository` 1–N `commit` | `commit.repository_id` is required. |
| `repository` 1–N `pull_request` | `pull_request.repository_id` is required. |
| `branch` 1–N `commit` | `commit.branch_id` is required and references `branch.branch_id`. The CT-03 commit record does not include a branch. |
| `pull_request` 1–N `pr_changed_file` | `pr_changed_file.pr_id` is required. |
| `pull_request` 1–N `pr_review` | `pr_review.pr_id` is required. |
| `branch.last_commit_sha` | String. Not a foreign key to `commit.sha`. |
| `pull_request.source_branch` and `target_branch` | Strings. Not foreign keys to `branch`. |
| `pr_review.commit_sha` | String. Not a foreign key to `commit.sha`. |

Scoped uniqueness after `eng001_0002`:

| Name | Columns |
|---|---|
| `uq_repository_org_provider_external` | `repository (organization_id, provider, provider_repository_id)` |
| `uq_repository_org_full_name` | `repository (organization_id, full_name)` |
| `uq_commit_repository_sha` | `commit (repository_id, sha)` |
| `uq_pull_request_repository_provider_pr` | `pull_request (repository_id, provider_pull_request_id)` |
| `uq_pr_review_pr_provider_review` | `pr_review (pr_id, provider_review_id)` |

These constraints allow multiple nulls. They do not reject duplicate provider ids until the id columns are populated. Branch `(repository_id, name)` is not unique.

## Common envelope

| CT-03 field | Current column | Status |
|---|---|---|
| `schema_version` | None | Not stored |
| `organization_id` | `repository.organization_id` `String(255)`, nullable, no foreign key | Mapped on the repository row only. Child rows reach it through `repository_id` or `pr_id`. |
| `connection_id` | None | Not stored |
| `delivery_id` | None | Not stored |
| `correlation_id` | None | Not stored |
| `entity_type` | None | Not stored. The target table is chosen by the importer, which does not exist yet. |
| `operation` | None | Not stored. Delete behavior is undecided. |
| `source.provider` | `repository.provider` `String(50)`, nullable | Mapped on the repository row only. The draft value for this contract is `github`. |
| `source.account_id` | None | Not stored |
| `source.external_id` | See each entity below | Mapped only where a provider id column exists. |
| `source.parent_external_id` | None as its own column | Resolved through the parent foreign key when that parent row exists. |
| `source.revision` | None | Not stored |
| `references.project_id` | None | Not stored. `task_pr_link.task_id` is a Team 2 task id, not a project id. |
| `references.repository_id` | `repository.repository_id` | Mapped when Team 5 already knows the canonical UUID. |
| `references.pull_request_id` | `pull_request.pr_id` | Mapped when Team 5 already knows the canonical UUID. |
| `record` | Entity sections below | Mapped field by field. |
| `observed_at` | None | Not stored. Do not write it into `created_at`. |
| `sent_at` | None | Not stored. |

`repository.created_at` and `repository.updated_at`, and the same columns on the other five models, are naive bookkeeping timestamps. They are not envelope times and they are not provider times.

## Provider external IDs

| Entity | Draft identity | Current column | Envelope `source.external_id` |
|---|---|---|---|
| Repository | `provider_repository_id` | `repository.provider_repository_id` | Same value. Example `101001`. |
| Branch | Parent `provider_repository_id` plus `name` | Parent id through `branch.repository_id`. Name in `branch.name`. | Example `101001:refs/heads/main` is not stored as its own column. |
| Commit | `sha` within a repository | `commit.sha`, unique with `repository_id` | Example uses the SHA as `source.external_id`. |
| Pull request | `provider_pull_request_id` | `pull_request.provider_pull_request_id` | Example `2042001`. |
| Changed file | Parent PR id plus `path` | Parent through `pr_changed_file.pr_id`. Path in `file_path`. | Example `2042001:src/security/tenant_context.py` is not stored as its own column. |
| Review | `provider_review_id` | `pr_review.provider_review_id` | Example `7001`. |

GitHub user ids stay in the string columns below. They are not written to Team 1 UUID columns.

| Draft user id | Column | Do not use |
|---|---|---|
| `author.provider_user_id` | `commit.author_provider_user_id` | No Team 1 column on `commit` |
| `committer.provider_user_id` | `commit.committer_provider_user_id` | No Team 1 column on `commit` |
| `author_external_id` | `pull_request.author_external_id` | `pull_request.created_by` |
| `reviewer_external_id` | `pr_review.reviewer_external_id` | `pr_review.reviewer_id` |

`pull_request.merged_by` is also a Team 1 UUID. The CT-03 pull-request record does not include it.

## Repository

Model: `Repository` in `api/app/models/repository.py`. Table: `repository`.

| CT-03 field | Column | Type and nullability | Status |
|---|---|---|---|
| `provider_repository_id` | `provider_repository_id` | `String(255)`, nullable | Mapped |
| `owner_login` | `owner_login` | `String(255)`, nullable | Mapped |
| `name` | `name` | `String(255)`, nullable | Mapped |
| `full_name` | `full_name` | `String(255)`, nullable | Mapped |
| `html_url` | `url` | `String(500)`, nullable | Mapped. The ERD column name is unchanged. |
| `default_branch` | `default_branch` | `String(100)`, nullable | Mapped. `branch.name` is `String(255)`, so a branch name can be longer than this column. |
| `visibility` | `visibility` | `String(50)`, nullable | Mapped as text. Draft values are `public`, `private`, and `internal`. No check constraint. |
| `archived` | `archived` | `Boolean`, nullable | Mapped |
| `disabled` | `disabled` | `Boolean`, nullable | Mapped |
| `provider_created_at` | `provider_created_at` | `DateTime(timezone=True)`, nullable | Mapped |
| `provider_updated_at` | `provider_updated_at` | `DateTime(timezone=True)`, nullable | Mapped |

Columns with no CT-03 record field: `repository_id`, `organization_id`, `provider`, `is_active`, `created_at`, `updated_at`.

## Branch

Model: `Branch` in `api/app/models/branch.py`. Table: `branch`.

| CT-03 field | Column | Type and nullability | Status |
|---|---|---|---|
| `provider_repository_id` | Parent `repository.provider_repository_id` | Through required `repository_id` | Resolved through parent |
| `name` | `name` | `String(255)`, nullable | Mapped |
| `head_sha` | `last_commit_sha` | `String(100)`, nullable | Mapped. Not a foreign key to `commit`. |
| `is_default` | `is_default` | `Boolean`, nullable | Mapped |
| `protected` | `protected` | `Boolean`, nullable | Mapped |
| `provider_updated_at` | `provider_updated_at` | `DateTime(timezone=True)`, nullable | Mapped |

Columns with no CT-03 record field: `branch_id`, `repository_id`, `created_at`, `updated_at`.

## Commit

Model: `Commit` in `api/app/models/commit.py`. Table: `commit`.

| CT-03 field | Column | Type and nullability | Status |
|---|---|---|---|
| `provider_repository_id` | Parent `repository.provider_repository_id` | Through required `repository_id` | Resolved through parent |
| `sha` | `sha` | `String(100)`, nullable | Mapped. Unique together with `repository_id`. |
| `parent_shas` | `parent_shas` | `JSON`, nullable | Mapped. An empty JSON list is the root-commit shape. This is not a PostgreSQL array. |
| `message` | `message` | `Text`, nullable | Mapped |
| `author.name` | `author_name` | `String(255)`, nullable | Mapped |
| `author.email` | `author_email` | `String(255)`, nullable | Mapped |
| `author.provider_user_id` | `author_provider_user_id` | `String(255)`, nullable | Mapped |
| `committer.name` | `committer_name` | `String(255)`, nullable | Mapped |
| `committer.email` | `committer_email` | `String(255)`, nullable | Mapped |
| `committer.provider_user_id` | `committer_provider_user_id` | `String(255)`, nullable | Mapped |
| `authored_at` | `authored_at` | `DateTime(timezone=True)`, nullable | Mapped |
| `committed_at` | `committed_at` | `DateTime(timezone=True)`, nullable | Mapped. PostgreSQL conversion of old values uses `AT TIME ZONE 'UTC'`. That conversion has not been run on PostgreSQL. |
| `html_url` | `html_url` | `Text`, nullable | Mapped |

`branch_id` is required and is not part of the CT-03 commit record. A commit cannot be inserted until a branch row exists.

Column with no CT-03 record field: `commit_id`, `created_at`.

## Pull request

Model: `PullRequest` in `api/app/models/pull_request.py`. Table: `pull_request`.

| CT-03 field | Column | Type and nullability | Status |
|---|---|---|---|
| `provider_repository_id` | Parent `repository.provider_repository_id` | Through required `repository_id` | Resolved through parent |
| `provider_pull_request_id` | `provider_pull_request_id` | `String(255)`, nullable | Mapped. Unique together with `repository_id`. |
| `number` | `number` | `Integer`, nullable | Mapped. Not unique with `repository_id`. |
| `title` | `title` | `String(500)`, nullable | Mapped |
| `body` | `description` | `Text`, nullable | Mapped. The ERD column name is unchanged. |
| `state` | `state` | `String(50)`, nullable | Mapped as text. Draft values are `open` and `closed`. No check constraint. |
| `draft` | `draft` | `Boolean`, nullable | Mapped |
| `source_branch` | `source_branch` | `String(255)`, nullable | Mapped. Not a foreign key to `branch`. |
| `target_branch` | `target_branch` | `String(255)`, nullable | Mapped. Not a foreign key to `branch`. |
| `head_sha` | `head_sha` | `String(100)`, nullable | Mapped |
| `base_sha` | `base_sha` | `String(100)`, nullable | Mapped |
| `author_external_id` | `author_external_id` | `String(255)`, nullable | Mapped |
| `created_at` | `provider_created_at` | `DateTime(timezone=True)`, nullable | Mapped to the provider column. Do not use naive `created_at`. |
| `updated_at` | `provider_updated_at` | `DateTime(timezone=True)`, nullable | Mapped to the provider column. Do not use naive `updated_at`. |
| `closed_at` | `closed_at` | `DateTime(timezone=True)`, nullable | Mapped |
| `merged_at` | `merged_at` | `DateTime(timezone=True)`, nullable | Mapped |
| `merge_commit_sha` | `merge_commit_sha` | `String(100)`, nullable | Mapped |
| `html_url` | `html_url` | `Text`, nullable | Mapped |

Team 1 columns with no CT-03 record field: `created_by`, `merged_by`. Other non-record columns: `pr_id`, `repository_id`, `created_at`, `updated_at`.

## Changed file

Model: `PrChangedFile` in `api/app/models/changed_file.py`. Table: `pr_changed_file`.

| CT-03 field | Column | Type and nullability | Status |
|---|---|---|---|
| `provider_repository_id` | Parent repository through `pr_id` | `pull_request.repository_id`, then `repository.provider_repository_id` | Resolved through parent |
| `provider_pull_request_id` | Parent `pull_request.provider_pull_request_id` | Through required `pr_id` | Resolved through parent |
| `path` | `file_path` | `String(500)`, nullable | Mapped. The ERD column name is unchanged. |
| `previous_path` | `previous_path` | `String(500)`, nullable | Mapped |
| `status` | `status` | `String(50)`, nullable | Mapped as text. Draft values are `added`, `modified`, `removed`, `renamed`, `copied`, `changed`, and `unchanged`. No check constraint. |
| `additions` | `additions` | `Integer`, nullable | Mapped |
| `deletions` | `deletions` | `Integer`, nullable | Mapped |
| `changes` | `changes` | `Integer`, nullable | Mapped |
| `patch_availability` | `patch_availability` | `String(50)`, nullable | Mapped as text. Draft values are `available`, `truncated`, `binary`, `not_available`, and `not_requested`. No check constraint. |
| `patch` | None | | Not stored |

Column with no CT-03 record field: `pr_file_id`, `pr_id`, `is_important`, `created_at`. There is no unique key on `(pr_id, file_path)`.

## Review

Model: `PrReview` in `api/app/models/pr_review.py`. Table: `pr_review`.

| CT-03 field | Column | Type and nullability | Status |
|---|---|---|---|
| `provider_repository_id` | Parent repository through `pr_id` | Same path as a changed file | Resolved through parent |
| `provider_pull_request_id` | Parent `pull_request.provider_pull_request_id` | Through required `pr_id` | Resolved through parent |
| `provider_review_id` | `provider_review_id` | `String(255)`, nullable | Mapped. Unique together with `pr_id`. |
| `reviewer_external_id` | `reviewer_external_id` | `String(255)`, nullable | Mapped |
| `state` | `state` | `String(50)`, nullable | Mapped as text. Draft values are `approved`, `changes_requested`, `commented`, `dismissed`, and `pending`. No check constraint. |
| `body` | `comments` | `Text`, nullable | Mapped. The ERD column name is unchanged. |
| `commit_sha` | `commit_sha` | `String(100)`, nullable | Mapped. Not a foreign key to `commit`. |
| `submitted_at` | `submitted_at` | `DateTime(timezone=True)`, nullable | Mapped |
| `html_url` | `html_url` | `Text`, nullable | Mapped |

Team 1 column with no CT-03 record field: `reviewer_id`. Other non-record columns: `review_id`, `pr_id`, `created_at`.

## Timestamps

| Use | Columns | Zone |
|---|---|---|
| Provider event already on the ERD | `commit.committed_at`, `pull_request.merged_at`, `pr_review.submitted_at` | Timezone-aware |
| Provider event added for CT-03 | `repository.provider_created_at`, `repository.provider_updated_at`, `branch.provider_updated_at`, `commit.authored_at`, `pull_request.provider_created_at`, `pull_request.provider_updated_at`, `pull_request.closed_at` | Timezone-aware |
| Row bookkeeping | Every `created_at` and `updated_at` | Naive. Not a provider or envelope time. |
| Envelope `observed_at` and `sent_at` | None | Not stored |

## Confirmed schema gaps

These are mismatches with the current tables. They do not depend on choosing a new wire rule.

- Draft-required record fields are nullable. `eng001_0003` was not created. No placeholder values are stored.
- `source.revision`, `delivery_id`, `connection_id`, `correlation_id`, `schema_version`, `operation`, `source.account_id`, `observed_at`, and `sent_at` have no columns. A retry, a conflict, and `ignored_stale` cannot be recorded on these tables.
- `references.project_id` has no column.
- `organization_id` and `provider` are stored on `repository` only.
- The branch envelope id `owner:ref` and the changed-file envelope id `pull_request:path` are not stored as their own columns.
- Branch name is not unique inside a repository. Changed-file path is not unique inside a pull request. Pull-request `number` is not unique inside a repository.
- `commit.branch_id` is required even though the CT-03 commit record has no branch.
- `patch` cannot be stored. `patch_availability` can. A null availability must not be treated as an empty patch.
- `repository.url` is `String(500)`. The other `html_url` columns are `Text`. `default_branch` is shorter than `branch.name`.
- `parent_shas` is JSON, not a PostgreSQL text array.
- Canonical ids are UUIDs. The draft acknowledgment examples use opaque strings such as `pull-request-example-42`. A UUID string can be that opaque id only if the identifier decision allows it.

## Unresolved CT-03 decisions

Do not add columns or constraints for these until the named decision is approved.

| Decision | What remains open |
|---|---|
| CT03-D01 | Whether Team 5 pushes to `POST /internal/v1/engineering/import`. No importer exists. |
| CT03-D02 | Workload identity and how `organization_id` is proven. The column is an opaque string, not a Team 1 foreign key. |
| CT03-D03 | Final external-id format for branches and changed files, and whether canonical ids stay UUIDs. |
| CT03-D04 | GitHub authorization mode and read scopes. Team 3 does not store credentials. |
| CT03-D05 | Delete and tombstone behavior, stale-revision comparison, force-push handling, whether `commit.branch_id` stays required, and whether branch name becomes unique per repository. |
| CT03-D06 | Whether patch text may be stored, and its size, redaction, classification, and retention. |
| CT03-D07 | Backfill and reconciliation. This mapping does not supply historical values. |
| CT03-D08 | HTTP status, error code, and retry limits. |
| CT03-D09 | Builds, workflow runs, and deployments. `build.py` and `deployment.py` are still empty. `deployment_metrics` does not exist. |
| CT03-D10 | Canonical read endpoints for Teams 4 and 5. |

Enum check constraints for `visibility`, pull-request `state`, changed-file `status`, review `state`, and `patch_availability` also wait on approval of those value sets. Promoting the nullable CT-03 columns to `NOT NULL` waits on a real backfill and on the precheck described with `eng001_0002`.
