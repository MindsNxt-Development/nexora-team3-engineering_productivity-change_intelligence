# Canonical engineering data model audit

Audit date: 2026-10-30. This document records findings only. It does not change models, migrations, endpoints, fixtures, or configuration.

Sources checked against the code:

- Team 3 SQLAlchemy models, Alembic revisions `eng001_0001` and `eng001_0002`, and `api/docs/eng-001-erd-deviations.md`.
- CT-03 version 0.1 draft, the checked-in draft fixtures, and `api/docs/ct03-canonical-field-mapping.md`. The wire contract is not finalized.
- Team 1 contract `team3_organizational_data_contract` version 1.0.0, supplied outside this repository. That document describes Team 1's schema and the references it asks Team 3 to store.
- Unit tests under `api/tests/unit`. This audit ran them: 34 passed, 7 skipped. The skipped tests are the unresolved CT-03 cases. No PostgreSQL server was contacted.

Team 2's project, epic, and task schema is not in this repository. This audit does not infer it.

## 1. Executive summary

Team 3 has a canonical schema for the 17 engineering tables from the ERD, and no running API. `eng001_0002` is the migration head. It scopes repository and commit identity by organization and repository, and it adds the CT-03 record columns that have a place in the current models. FastAPI entrypoints, routers, schemas, services, and the Team 1, Team 2, and Team 5 clients are empty files.

The model does not duplicate Team 1's organization, department, team, employee, user, or RBAC tables, and it does not store GitHub credentials. Employee references that exist are nullable UUIDs with no database foreign key. GitHub user ids are separate strings.

The model is not yet aligned with Team 1's identifier contract or with a finalized CT-03 ingestion contract.

- `repository.organization_id` is a nullable `String(255)`. Team 1's contract says the organization identifier is an immutable UUID. CT-03's draft calls it an opaque string, and that draft is not approved. Those two contracts disagree, and the column matches neither a required UUID nor a proven tenant.
- Department and team identifiers are absent. Team 1 has no historical department or team transfer table. Team 3 also has no point-in-time snapshot of those UUIDs.
- Commits store author name, email, and provider user id. They have no `employee_id`. Team 1's recommended committer-identity record does not exist. Unmapped GitHub authors can be stored on the commit, and they cannot be reused as a verified personnel link.
- CT-03 envelope, delivery, revision, delete, stale-order, and patch-text behavior have nowhere to live. Branch name and changed-file path are not unique. `commit.branch_id` is required even though the CT-03 commit record has no branch.
- Productivity and change-intelligence tables exist as storage. Their service modules are empty. DORA deployment and incident events are not in the schema. Team 2 intent, acceptance criteria, and project ids are not stored, and their shape is unconfirmed.

Ingestion should wait until the organization-identifier conflict, CT03-D01, D02, D03, D05, D06, D08, and durable receipt semantics are decided. Team 3 can later add foreign-key indexes and metric-unit rules without another team's schema. Team 3 should not add an employee, department, or team master, a cross-database foreign key, a patch column, a receipt table, or a Team 2 task schema until those decisions are approved.

## 2. Current implementation overview

The repository root holds `api/` and `ui/`. The UI directories contain `.gitkeep` files only.

Implemented backend:

| Area | What is in the code |
|---|---|
| Persistence | One SQLAlchemy 2 `Base` and session factory in `api/app/core/database.py`. `DATABASE_URL` comes from settings. |
| Models | 17 mapped tables, registered from `api/app/models/__init__.py`. `build.py` and `deployment.py` are empty and are not mapped. |
| Migrations | `eng001_0001` creates the 17 tables. `eng001_0002` adds CT-03 columns, drops global `full_name` and `sha` uniqueness, and adds five scoped unique constraints. `down_revision` of `eng001_0002` is `eng001_0001`. |
| Tests | Metadata, relationship, CT-03 column, and draft field-mapping tests. They do not connect to PostgreSQL. |
| Docs | ERD deviations, CT-03 field mapping, ingestion design, and readiness checklist. |

Not implemented:

| Area | Evidence |
|---|---|
| HTTP API | `api/app/main.py`, `api/app/api/router.py`, and every module under `api/app/api/v1/` are empty. There is no route, schema, or response model. |
| Security | `api/app/core/security.py` is empty. There is no workload-identity check and no RBAC copy. |
| Services | Metrics, change intelligence, pull requests, engineering data, and work-code resolvers are empty files. |
| Other teams | `team1_client.py`, `team2_client.py`, and `team5_client.py` are empty. |
| Live database | This audit did not apply migrations to PostgreSQL. SQLite `create_all` coverage exists in the unit tests. |

Primary keys are application `uuid4` values. The migrations do not add a server-side UUID default. Foreign keys are declared without `ON DELETE` or `ON UPDATE`. PostgreSQL's default for an omitted action is `NO ACTION`. No `Index` and no `CheckConstraint` exist in the models or migrations. The only indexes implied by the schema are primary-key indexes and the five unique constraints.

Bookkeeping `created_at` and `updated_at` columns are `DateTime(timezone=False)`. Provider event columns added or converted by `eng001_0002` are `DateTime(timezone=True)`: repository provider created and updated times, branch `provider_updated_at`, commit `authored_at` and `committed_at`, pull-request provider created and updated times, `closed_at`, `merged_at`, and review `submitted_at`.

## 3. Existing ERD and table inventory

The ERD remains the naming source. `api/docs/eng-001-erd-deviations.md` matches the code on these points: no foreign keys to Team 1 or Team 2, no `expected_scope_id`, no `task_pr_link_id`, branch and SHA links stored as strings, `deployment_metrics` and `incident_pr_link` omitted, and `analyzed_by` kept as `String(50)`.

`eng001_0001` still creates global unique constraints on `repository.full_name` and `commit.sha`. `eng001_0002` drops those and replaces them. A database that has only applied `eng001_0001` does not have the scoped keys.

| Table | Primary key | Foreign keys | Unique constraints | Role |
|---|---|---|---|---|
| `repository` | `repository_id` | None | `(organization_id, provider, provider_repository_id)`, `(organization_id, full_name)` | Canonical repository |
| `branch` | `branch_id` | `repository_id` required | None | Branch metadata |
| `commit` | `commit_id` | `repository_id` required, `branch_id` required | `(repository_id, sha)` | Commit metadata |
| `pull_request` | `pr_id` | `repository_id` required | `(repository_id, provider_pull_request_id)` | Pull request |
| `pr_changed_file` | `pr_file_id` | `pr_id` required | None | Changed file |
| `pr_review` | `review_id` | `pr_id` required | `(pr_id, provider_review_id)` | Review |
| `task_pr_link` | `link_id` | `pr_id` required. `task_id` required UUID, no FK | None | Task-to-PR correlation |
| `commit_pr_link` | `link_id` | `commit_id` and `pr_id` required | None | Commit-to-PR correlation |
| `code_component` | `component_id` | `repository_id` required | None | Component catalog |
| `component_dependency` | `dependency_id` | `component_id` and `depends_on_component_id` required | None | Dependency edge |
| `pr_metrics` | `pr_metric_id` | `pr_id` required | None | Stored PR metric values |
| `review_metrics` | `review_metric_id` | `pr_id` required. `reviewer_id` UUID, no FK | None | Stored review metric values |
| `change_analysis` | `analysis_id` | `pr_id` required | None | Analysis header |
| `change_finding` | `finding_id` | `analysis_id` required, `component_id` optional | None | Finding |
| `expected_change_scope` | `scope_id` | `pr_id` required | None | Expected scope text |
| `actual_change_scope` | `actual_scope_id` | `pr_id` required | None | Actual scope text |
| `scope_finding` | `scope_finding_id` | `actual_scope_id` required | None | Scope deviation finding |

Cardinality in the mapped relationships is one-to-many from repository to branch, commit, pull request, and component; from pull request to changed file, review, task link, commit link, metrics, analysis, and both scope tables; from analysis to finding; from actual scope to scope finding; and from component to dependency edges. `commit.branch_id` is many commits to one branch. Nothing in the schema makes metrics, analyses, or scopes one-to-one with a pull request.

Non-key columns are nullable, including provider ids, SHAs, titles, metric integers, and the Team 1 UUID columns. `task_pr_link.task_id` is the exception among external references: it is `NOT NULL` and still not a foreign key.

## 4. Team 1 alignment findings

Team 1 owns organization, department, team, employee, user, and RBAC. The Team 3 schema contains none of those tables and none of their business codes (`organization.code`, `department.code`, `team.code`, `employee_code`). That boundary is intact.

Team 1's contract also says Team 3 should store Team 1 UUIDs and should not copy an employee master. The findings below separate that requirement from a database foreign key into Team 1. CT-03 prohibits direct cross-team database access. A PostgreSQL foreign key from Team 3 to Team 1's tables would cross that boundary. The aligned shape is a UUID value with no database foreign key.

### T1-01 Organization identifier type and nullability

| | |
|---|---|
| Existing implementation | `repository.organization_id` is `String(255)`, nullable, with no foreign key. It participates in both repository unique constraints. Child tables do not copy it. |
| Expected requirement | Team 1 section 1.1 and section 7.1: `organization_id` is the immutable UUID primary key of `organization`. CT-03 section 7, still draft: `organization_id` is a required opaque string, and the body field does not prove tenancy. |
| Gap or mismatch | The column can store a UUID rendered as text, and it can also store a non-UUID. It can be null. The Team 1 contract and the CT-03 draft do not describe the same type. |
| Impact | Tenant isolation and repository uniqueness are not enforceable until the identifier form is fixed and populated. A string unique constraint does not give UUID comparison or a UUID check. |
| Priority | Critical |
| Recommended resolution | Keep a single organization identifier column. Change its type only after Team 1, Team 5, and the coordinator agree whether the stored value is a UUID or an opaque string that is required to be that UUID. Leave it nullable until a real backfill has no nulls. Do not add a foreign key to Team 1. |
| Cross-team confirmation | Required. Team 1, Team 5, and the project coordinator. |

### T1-02 Department and team identifiers

| | |
|---|---|
| Existing implementation | No `department_id` or `team_id` column exists on any Team 3 table. |
| Expected requirement | Team 1 sections 1.2, 1.3, and 5: department and team ids are immutable UUIDs. Department and team reassignment overwrites `employee.department_id` and `employee.team_id`. Section 9.2 states that no historical department or team transfer log exists. Manager history does exist, in `employee_reporting`, and Team 3 does not store that either. |
| Gap or mismatch | Team 3 cannot attribute a repository, commit, pull request, or review to a department or team from its own tables. Looking up the employee's current department would follow Team 1's current pointer, including after a transfer. The department or team at the time of the commit cannot be reconstructed from either schema. |
| Impact | Team-level and department-level productivity would describe the employee's current assignment, not the assignment when the code change happened. |
| Priority | High |
| Recommended resolution | Do not create department or team master tables. If point-in-time attribution is required, store Team 1's `department_id` and `team_id` UUIDs as nullable snapshots on the engineering event that needs them, with no foreign key. If current-assignment attribution is enough, resolve department and team through Team 1 at read time and store nothing. |
| Cross-team confirmation | Required. Team 1 owns the lifecycle. Team 3 must confirm which attribution rule the product uses. |

### T1-03 Employee identifier on engineering events

| | |
|---|---|
| Existing implementation | Nullable UUID columns with no foreign key: `pull_request.created_by`, `pull_request.merged_by`, `pr_review.reviewer_id`, `review_metrics.reviewer_id`, `task_pr_link.created_by`. `commit` has `author_name`, `author_email`, `author_provider_user_id`, and the same three committer fields. It has no employee UUID. There is no `committer_identity` table and no `user_id` column. |
| Expected requirement | Team 1 section 7.1 recommends a Team 3 `committer_identity` row whose `employee_id` is a nullable UUID. Section 7.2 says an unmapped GitHub author still keeps the commit, and an inactive employee keeps the same `employee_id` because departure is a soft deactivation. `employee_id` and `user.user_id` are different identifiers. |
| Gap or mismatch | Pull-request and review rows have a place for one employee UUID each. Commit rows do not. Nothing records a durable, reusable author-to-employee link, a verified flag, or which of `employee_id` and `user_id` the existing UUID columns mean. The column names are the ERD names, not `employee_id`. |
| Impact | Commit activity and review metrics cannot be grouped by person until a mapping rule exists. A later job could write an employee UUID into `created_by` or `reviewer_id` and silently mean the wrong Team 1 id. |
| Priority | High |
| Recommended resolution | Keep GitHub ids in the string columns. Use the existing UUID columns only for Team 1 `employee.employee_id`, and document that rule before any writer is added. Add a committer-identity record only if Team 1 and Team 3 approve it. Do not create an employee table. Do not match email in this phase. Team 1's email search is a recommendation, and `team1_client.py` has no implementation. |
| Cross-team confirmation | Required. Team 1 for `employee_id` versus `user_id` and for the match rule. |

### T1-04 Unmapped GitHub identities and inactive employees

| | |
|---|---|
| Existing implementation | Provider user columns are nullable strings and are not foreign keys. Employee UUID columns are nullable. No Team 3 column stores `employee.status` or `employee.is_active`. |
| Expected requirement | Team 1 section 7.2: personal and GitHub noreply emails remain stored with `employee_id` null. Inactive employees remain valid historical references. |
| Gap or mismatch | The nullability allows an unmapped author and does not block an inactive employee UUID. There is no identity row that says the author was considered and left unmapped, and there is no writer that preserves the link after deactivation. Those behaviors are untested because ingestion does not exist. |
| Impact | The schema does not drop commits for lack of an employee. It also does not yet implement the mapping workflow Team 1 described. |
| Priority | Medium |
| Recommended resolution | Keep employee UUID columns nullable. When a mapping job is approved, leave the UUID null for an unmatched author and keep the provider identity. Do not delete or rewrite historical UUID values because Team 1 marks the employee inactive. |
| Cross-team confirmation | Required for the matching workflow. The nullability itself does not need a schema change. |

### T1-05 GitHub username

| | |
|---|---|
| Existing implementation | `repository.owner_login` is the provider owner of the repository. Commit author identity is name, email, and `author_provider_user_id`. There is no person-level GitHub login column. |
| Expected requirement | Team 1 section 9.3: Team 1's `employee` table does not store a GitHub handle. Team 3 either stores that handle beside its own identity record or asks Team 1 for a future column. |
| Gap or mismatch | Team 3 can store the provider's numeric user id. It cannot store the GitHub login as its own field. `owner_login` is not that field. |
| Priority | Medium |
| Recommended resolution | Leave Team 1's employee table unchanged. If the identity record in T1-03 is approved, include the GitHub login there as an optional string. Until then, do not add the column to `commit` or `employee`. |
| Cross-team confirmation | Required. Team 1 already marked this as an open question. |

### T1-06 Analysis actor

| | |
|---|---|
| Existing implementation | `change_analysis.analyzed_by` is `String(50)`, nullable, with no foreign key. The ERD specifies that type. |
| Expected requirement | Team 1 personnel references are UUIDs. A UUID text value is 36 characters, so the width can hold one, and the column is not a UUID type. |
| Gap or mismatch | An analysis actor cannot be constrained or indexed as an employee UUID. The ERD and the Team 1 contract disagree. |
| Impact | Risk and analysis history cannot be joined reliably to an employee. |
| Priority | Low |
| Recommended resolution | Keep the ERD type until Team 3 decides that this actor is an employee. If it is, store `employee_id` as a UUID with no foreign key, in a later approved migration. |
| Cross-team confirmation | Required only if the actor must be a Team 1 employee. |

### T1-07 Boundary that is already aligned

| | |
|---|---|
| Existing implementation | No organization, department, team, employee, user, credential, role, or permission table. No business-code column. No password, token, or GitHub credential column. |
| Expected requirement | Team 1 owns that master data. Team 3 references it. |
| Gap or mismatch | None in the table set. |
| Impact | Team 3 is not a second HRMS. |
| Priority | Low |
| Recommended resolution | Preserve this boundary. |
| Cross-team confirmation | Not required. |

## 5. Team 5 CT-03 alignment findings

CT-03 version 0.1 is a draft. Requirements for the handoff are approved. Endpoint, authentication, required-field nullability, deletion, stale revision, patch storage, and error codes are not approved. The fixtures in `api/tests/fixtures/ct03/` carry `contract_status: draft`. Field-mapping tests check where a draft value would go. They do not accept a delivery.

Team 5 owns connectivity, webhooks, retrieval, sync, retries, and delivery infrastructure. None of that is implemented in Team 3, and Team 3's empty `team5_client.py` does not call GitHub. That ownership split matches the draft.

### CT-01 Record fields that have a column

The draft record fields below have a current column. Names that differ are the ERD names.

| Entity | Draft field | Current column |
|---|---|---|
| Repository | `provider_repository_id`, `owner_login`, `name`, `full_name`, `default_branch`, `visibility`, `archived`, `disabled`, `provider_created_at`, `provider_updated_at` | Same names |
| Repository | `html_url` | `url` `String(500)` |
| Repository envelope | `organization_id`, `source.provider` | `organization_id`, `provider` on this row only |
| Branch | `name`, `is_default`, `protected`, `provider_updated_at` | Same names |
| Branch | `head_sha` | `last_commit_sha` |
| Commit | `sha`, `parent_shas`, `message`, author and committer name, email, and provider user id, `authored_at`, `committed_at`, `html_url` | Same names, with author and committer flattened |
| Pull request | provider PR id, `number`, `title`, `state`, `draft`, branch names, SHAs, `author_external_id`, close and merge times, `html_url` | Same names |
| Pull request | `body` | `description` |
| Pull request | `created_at`, `updated_at` | `provider_created_at`, `provider_updated_at` |
| Changed file | `path` | `file_path` |
| Changed file | `previous_path`, `status`, `additions`, `deletions`, `changes`, `patch_availability` | Same names |
| Review | `provider_review_id`, `reviewer_external_id`, `state`, `commit_sha`, `submitted_at`, `html_url` | Same names |
| Review | `body` | `comments` |

Parent provider ids on branch, commit, pull request, changed file, and review are not copied onto the child. The child reaches them through `repository_id` or `pr_id`. GitHub user strings are not written to `created_by`, `merged_by`, or `reviewer_id`.

### CT-02 Fields and behaviors the canonical tables cannot store

| | |
|---|---|
| Existing implementation | No columns for `schema_version`, `connection_id`, `delivery_id`, `correlation_id`, `entity_type`, `operation`, `source.account_id`, `source.revision`, `source.parent_external_id`, `references.project_id`, `observed_at`, or `sent_at`. No receipt table. No `patch` column. Branch external id and changed-file external id are not columns. `pr_changed_file` has no provider timestamp and no head SHA. |
| Expected requirement | CT-03 sections 7, 9, and 11 propose these as delivery and ordering data. Section 13 says patch text stays disabled until size, redaction, classification, and retention are approved. `references.project_id` is not `task_pr_link.task_id`. |
| Gap or mismatch | A retry, a conflicting body, a stale event, a delete, and a correlation id cannot be recorded. Non-null patch text cannot be stored. Putting envelope times into `created_at` or `updated_at` would mix bookkeeping with provider time. The mapping tests already reject that placement. |
| Impact | At-least-once delivery would create duplicate branch and changed-file rows, and an out-of-order pull request would overwrite a newer row if a writer used arrival order. |
| Priority | Critical |
| Recommended resolution | Keep these values out of the 17 entity tables until the named CT-03 decision approves a store. Do not treat the draft acknowledgment samples as approved statuses. The readiness checklist already lists the blocking decisions. |
| Cross-team confirmation | Required. Team 5 and the coordinator for D01, D03, D05, D06, D08, and receipt semantics. |

### CT-03 Parent relationships

| | |
|---|---|
| Existing implementation | `branch.repository_id`, `commit.repository_id`, `pull_request.repository_id`, `pr_changed_file.pr_id`, and `pr_review.pr_id` are required foreign keys. `commit.branch_id` is also required. `source_branch`, `target_branch`, `last_commit_sha`, `head_sha`, `base_sha`, `merge_commit_sha`, and `pr_review.commit_sha` are strings without foreign keys. Draft fixtures use `references.repository_id` values such as `repository-example-01`, which are not UUIDs. |
| Expected requirement | The draft says Team 5 sends a repository before its children and a pull request before its files and reviews, and that a missing parent is retryable. The comparison and HTTP mapping are CT03-D05 and CT03-D08. Canonical id format is CT03-D03. |
| Gap or mismatch | The foreign keys can represent the parent once the parent row exists. The draft reference strings cannot be stored in the UUID primary keys. A commit still needs a branch the payload does not contain. No check forces `commit.repository_id` to equal the repository of `commit.branch_id`. |
| Impact | Commit ingestion cannot insert a row without inventing a branch. A branch in one repository could be attached to a commit row whose `repository_id` points elsewhere. |
| Priority | Critical for commit insert. High for the repository consistency check. |
| Recommended resolution | Do not invent a branch, a default branch row, or a UUID for the example reference strings. Decide `commit.branch_id` under CT03-D05. Add a same-repository check only with that decision. |
| Cross-team confirmation | Required. Team 5 supplies the parent ids. Team 3 owns the stored key. |

### CT-04 Identity inside a parent

| | |
|---|---|
| Existing implementation | Repository identity is scoped by organization, provider, and provider repository id, and also by organization plus `full_name`. Commit identity is `(repository_id, sha)`. Pull-request identity is `(repository_id, provider_pull_request_id)`. Review identity is `(pr_id, provider_review_id)`. `pull_request.number` is not unique. `branch.name` is not unique per repository. `(pr_id, file_path)` is not unique. PostgreSQL unique constraints allow multiple nulls, so empty provider ids do not collide. |
| Expected requirement | The draft describes provider ids as the stable external identity, a branch name as unique within a repository, and a pull-request number as repository-scoped. Branch and changed-file external-id formats are CT03-D03. Uniqueness of branch name is CT03-D05. |
| Gap or mismatch | Repository, commit, pull request, and review can be upserted by the scoped keys once those columns are non-null and stale rules exist. Branch and changed file cannot. Two changed-file rows can share one path, and nothing records which head SHA that row describes. |
| Impact | File and branch history cannot be idempotent. A pull-request number alone is not a safe match key. |
| Priority | High |
| Recommended resolution | Keep provider pull-request id and provider review id as the match keys already implemented. Add branch and changed-file uniqueness only after D03 and D05 define the identity, including whether a changed file is one current row or a snapshot per head. |
| Cross-team confirmation | Required for branch and changed file. The four existing scoped keys do not need a new decision. |

### CT-05 Upsert, delete, duplicates, stale updates, and missing parents

| | |
|---|---|
| Existing implementation | No endpoint, no `operation` column, no tombstone, no `source.revision`, and no receipt. Draft examples include `applied`, `duplicate`, `ignored_stale`, and `PARENT_NOT_READY`. Tests mark those outcomes unresolved. |
| Expected requirement | CT-03 sections 9 through 11 propose those outcomes and say the exact rules require approval. |
| Gap or mismatch | The schema can hold a current row for the entities whose unique keys exist. It cannot tell a retry from a conflict, ignore a stale revision, apply a delete, or return a durable receipt. |
| Impact | Implementing a writer now would choose unpublished behavior. |
| Priority | Critical |
| Recommended resolution | Leave the behaviors unimplemented. The ingestion design already describes them as conceptual and blocked. |
| Cross-team confirmation | Required. |

### CT-06 Patch availability

| | |
|---|---|
| Existing implementation | `pr_changed_file.patch_availability` is a nullable `String(50)`. There is no `patch` column and no check constraint on the draft values `available`, `truncated`, `binary`, `not_available`, and `not_requested`. |
| Expected requirement | The draft requires an availability value and treats patch text as optional and unapproved. `truncated`, `binary`, and `not_available` must stay explicit. |
| Gap or mismatch | Availability can be stored. Patch text cannot. The availability value is not constrained, and a null availability is indistinguishable from "not yet set". |
| Impact | A writer that stored a row and dropped patch text would acknowledge content Team 3 did not keep. |
| Priority | High |
| Recommended resolution | Persist `patch_availability` when the rest of the changed-file identity is approved. Refuse a non-null `patch` until CT03-D06. Do not add an enum constraint until the value set is approved. |
| Cross-team confirmation | Required for patch text and for closing the enum set. |

### CT-07 Storage widths that are not contract limits

| | |
|---|---|
| Existing implementation | `repository.url` is `String(500)`. Other `html_url` columns are `Text`. `default_branch` is `String(100)` while `branch.name` is `String(255)`. SHAs are `String(100)`. `parent_shas` is JSON, not a PostgreSQL array. Identifier strings added in `eng001_0002` are `String(255)` or `String(50)`. |
| Expected requirement | CT-03 does not define these widths. The draft says unknown numeric limits must not be invented. |
| Gap or mismatch | A repository HTML URL longer than 500 characters, or a default branch name longer than 100 characters, cannot be stored as those columns are defined. |
| Impact | Some otherwise valid repository records would fail at insert time. |
| Priority | Low |
| Recommended resolution | Treat the widths as current physical limits. Widen `url` and `default_branch` only if an approved fixture or provider sample exceeds them. Do not publish them as CT-03 limits. |
| Cross-team confirmation | Not required unless Team 5 has a payload that exceeds a width. |

## 6. Missing fields and relationships

This section collects gaps that are not only CT-03 envelope gaps.

| ID | Existing implementation | Expected requirement | Gap or mismatch | Impact | Priority | Recommended resolution | Confirmation |
|---|---|---|---|---|---|---|---|
| MF-01 | Commit has no employee UUID. | Team 1 committer link, with null allowed. | No reusable identity. | Personnel metrics have no commit key. | High | Resolve through T1-03. Do not add the table in this audit. | Team 1 |
| MF-02 | No `department_id` or `team_id`. | Point-in-time attribution is not provided by Team 1. | No snapshot and no transfer log. | Team metrics follow a later lookup only. | High | Resolve through T1-02. | Team 1 and Team 3 |
| MF-03 | `commit.branch_id` required. Draft commit has no branch. | A commit parent the payload can supply. | Insert is blocked without an invented branch. | Commit ingestion. | Critical | CT03-D05. | Team 5 and Team 3 |
| MF-04 | Changed file has no revision, head SHA, or unique path. | A current row or a snapshot. The draft does not choose. | Retries duplicate rows. Head updates have no version. | File impact and churn. | High | CT03-D03 and D05. | Team 5 and Team 3 |
| MF-05 | `actual_change_scope` has no `expected_scope_id`. | ERD draws expected scope to actual scope without a column. Deviations doc records that omission. | Expected and actual meet only through `pr_id`. Many of each can exist. | Scope deviation has no pair. | High | Team 3 decides whether one actual row points at one expected row. Do not invent the column until that cardinality is confirmed. | Team 3 |
| MF-06 | `commit_pr_link` has no `task_pr_link_id`. | ERD draws the link without that column. | A commit-PR link is not tied to a task link. | Task-to-commit correlation is indirect. | Medium | Keep the ERD shape unless product correlation requires the extra key. | Team 3. Team 2 only if the task link must carry Team 2 fields. |
| MF-07 | Scope `components` and `files`, and analysis `changed_components`, are `Text`. | Structured comparison with `code_component` and `pr_changed_file`. | No foreign key from a scope entry to a component or file row. | Impact and scope math cannot join. | High | Keep text until an approved structure exists. A child table is a new table and needs a cardinality decision. | Team 3 |
| MF-08 | `change_finding.file_path` and optional `component_id`. | File and component impact. | The file path is not a foreign key to `pr_changed_file`. | Findings can name a path that is not a changed-file row. | Medium | Keep the optional component FK. Add a changed-file FK only after changed-file identity is unique. | Team 3 |
| MF-09 | No test-recommendation table or column. | Mode A lists test recommendations. | `change_finding.description` can hold prose. Nothing stores a structured recommendation or a test identifier. | Recommendations would be unstructured text. | Medium | Use `change_finding` if prose is enough. Add a table only after the recommendation shape is specified. | Team 3 |
| MF-10 | No deployment or incident table. `build.py` and `deployment.py` are empty. | DORA needs deployment and failure events. CT03-D09 leaves them out of the first slice. | The 17 tables cannot compute deployment frequency, lead time to deploy, change failure rate, or restore time. | DORA is unsupported. | High | Leave the tables out until D09 and incident ownership are decided. | Coordinator and the owning teams |
| MF-11 | `pr_metrics` integers have no unit. `review_time_minutes` names minutes. | Cycle time, review time, and turnaround need a unit. | `time_to_first_review` and `time_to_merge` cannot be aggregated safely. | Published metrics could mix units. | Medium | Define the unit in a Team 3 rule before calculating. No contract change is required to document the unit. | Team 3 |

## 7. Constraint and index gaps

| ID | Existing implementation | Expected requirement | Gap or mismatch | Impact | Priority | Recommended resolution | Confirmation |
|---|---|---|---|---|---|---|---|
| IX-01 | No `Index` objects. Foreign-key columns that are not the leading column of a unique constraint have no index: `branch.repository_id`, `commit.branch_id`, `pr_changed_file.pr_id`, `task_pr_link.pr_id`, `commit_pr_link.commit_id`, `commit_pr_link.pr_id`, `code_component.repository_id`, both dependency foreign keys, `pr_metrics.pr_id`, `review_metrics.pr_id`, `change_analysis.pr_id`, both scope `pr_id` columns, `change_finding.analysis_id`, `change_finding.component_id`, and `scope_finding.actual_scope_id`. | Parent and child lookups for ingestion and metrics. | PostgreSQL does not automatically index foreign keys. | Child lookups and deletes of a parent will scan as data grows. | Medium | Add indexes for those foreign keys in a later migration. This does not change the contract. | Not required |
| IX-02 | Branch has no unique `(repository_id, name)`. Changed file has no unique `(pr_id, file_path)`. | Draft branch identity. Snapshot rule unresolved. | See CT-04. | Duplicate children. | High | Wait for D03 and D05. | Required |
| IX-03 | `pull_request.number` is not unique. | Draft says the number is repository-scoped. The implemented match key is the provider PR id. | Two rows in one repository could share a number if their provider ids differ, or if provider id is null. | Number-based lookup is unsafe. | Medium | Keep provider PR id as the key unless D03 also requires a unique number. | Required before adding the unique constraint |
| IX-04 | No unique `(commit_id, pr_id)` or `(task_id, pr_id)`. No unique on `pr_id` for metrics, analysis, or scope. | The ERD does not draw those uniques. The deviations doc leaves them off. | Duplicate links and duplicate metric rows are valid in the current schema. | Double-counted cycle time and repeated task links. | Medium | Team 3 confirms whether each pair or each PR has one row before a unique constraint is added. | Team 3 |
| IX-05 | No check that `commit.repository_id` matches `branch.repository_id`. No check that the two dependency endpoints belong to one repository. | A commit and its branch share a repository. A dependency stays inside one repository unless cross-repo dependencies are in scope. | The foreign keys allow a mismatched pair. | Wrong repository attribution. | High | Add the check with the commit-branch decision. Confirm dependency scope before constraining it. | Team 3 for the check. D05 for the branch rule. |
| IX-06 | No check constraints on visibility, state, status, severity, risk, or patch availability. `expansion_percentage` is `Numeric(5, 2)` with no range check. | Draft enums are not approved. The ERD does not list the allowed strings. | Any string that fits the column can be stored. | Metrics and risk labels can diverge. | Low | Add checks only after each value set is approved. | Required for CT-03 enums |
| IX-07 | Unique constraints do not treat nulls as equal. | Scoped identity once ids are present. | Legacy or partial rows with null organization id, provider id, SHA, or review id are not deduplicated. | Two unlabeled repositories can share one GitHub id. | High | Application writes, when they exist, must send the identity columns. `NOT NULL` waits for a zero-null precheck and for the required-field decision. Do not backfill sentinels. | Team 3 for the precheck. CT-03 for which fields are required. |
| IX-08 | Foreign keys omit `ON DELETE` and `ON UPDATE`. | Delete behavior is CT03-D05. | Parents cannot be removed while children exist. There is no cascade and no tombstone. | A delete implementation has no approved row effect. | Medium | Keep `NO ACTION` until D05. Do not add `CASCADE`. | Required |

`uq_repository_org_provider_external`, `uq_repository_org_full_name`, `uq_commit_repository_sha`, `uq_pull_request_repository_provider_pr`, and `uq_pr_review_pr_provider_review` match the post-`eng001_0002` models. Tests assert those five names and no others.

## 8. Tenant isolation findings

| ID | Existing implementation | Expected requirement | Gap or mismatch | Impact | Priority | Recommended resolution | Confirmation |
|---|---|---|---|---|---|---|---|
| TN-01 | Organization id lives only on `repository`, as a nullable string. | Team 1: one immutable organization UUID per tenant. CT-03 draft: the same provider id may appear in two organizations, and the caller must prove the organization. | See T1-01. Child rows are isolated only by joining to `repository`. | A query that filters a child table without that join has no tenant column to use. | Critical | Keep child organization ids off the child tables unless a later decision denormalizes them. Every future read and write includes the parent repository's organization id. Fix the column type through T1-01. | Required |
| TN-02 | `security.py` and the API are empty. | CT03-D02: fail closed when workload identity, audience, or organization proof fails. A body `organization_id` is not proof. | No check exists to enforce the rule. | The schema's unique key cannot protect an endpoint that does not exist yet. The endpoint must not be built on the body field alone. | Critical | Implement the check only after Team 1's workload contract and D02 name the credential and the organization claim. | Team 1 and the coordinator |
| TN-03 | The repository unique key includes `organization_id` and `provider`. | Two tenants may reference the same GitHub repository id. | The constraint supports that once all three columns are non-null. Null organization ids do not. | The multi-tenant key is present and not yet reliable for partial rows. | High | Same as IX-07. | Required before `NOT NULL` |
| TN-04 | No row level security policy in the migrations. | Tenant isolation for every query. | Isolation is an application rule. The database will return any row the connection can read. | A shared database role can read across organizations. | High | Application filters are required with the API. Database RLS is a separate operations decision and is not specified by the current contracts. | Coordinator if RLS is required |

Team 3 does not store a second copy of Team 1 membership. That is the correct boundary. It also means Team 3 cannot, today, prove that an employee UUID belongs to the repository's organization.

## 9. Engineering metrics readiness

The metric tables can store integers. Nothing calculates them. `api/app/services/metrics/pr_metrics.py`, `engineering_insights.py`, and `dora_metrics.py` are empty. `api/app/api/v1/metrics.py` is empty.

| ID | Question | What the schema can hold | What is missing | Priority | Resolution | Confirmation |
|---|---|---|---|---|---|---|
| EM-01 | PR cycle time | `pull_request.provider_created_at` and `merged_at` are timezone-aware. `pr_metrics.time_to_merge` is a nullable integer with no unit. | No calculator. Multiple `pr_metrics` rows per PR are allowed. Open pull requests have null `merged_at`. | Medium | Define the unit and the single-row rule, then compute from the two timestamps after ingestion exists. | Team 3 for the unit |
| EM-02 | Time to first review and review turnaround | `pr_review.submitted_at` is timezone-aware. `pr_metrics.time_to_first_review` has no unit. `review_metrics.review_time_minutes` is in minutes and is keyed by PR plus an optional employee UUID, not by `pr_review.review_id`. | No link from a metric row to a review event. No rule for which review is first. | Medium | Compute from `submitted_at` and `provider_created_at` after those columns are populated. Tie a metric to a review only after review identity is stable. | Team 3 |
| EM-03 | Code churn | `pr_changed_file` and `pr_metrics` have additions and deletions. | Commit rows have no line counts. Changed-file rows are not versioned. Patch text is absent, so churn cannot be recomputed from a diff. | Medium | Use provider addition and deletion counts. Do not derive them from patch text before D06. | Team 3. D06 only if diffs are required |
| EM-04 | Commit activity | `commit` stores SHA, message, author, committer, and commit time. | `branch_id` blocks insert from the current CT-03 record. No employee UUID. No service. | High | Unblock through CT-03 and T1-03 before publishing activity by person or team. | Team 5 and Team 1 |
| EM-05 | DORA | Not representable. No deployment time, environment, incident, or restore event. | CT03-D09. `deployment_metrics` and `incident_pr_link` were omitted on purpose. | High | Do not add those tables in the first slice. Lead time to production, deployment frequency, change failure rate, and MTTR stay out of range. | Coordinator |

PR cycle time and review timing are the only productivity measures whose source timestamps already exist on the canonical tables. They still need populated rows, a unit, and a writer.

## 10. Change intelligence readiness

Mode A, as scoped for this audit, is proactive pull-request analysis: intended work compared with actual code, file impact, dependency impact, risk, and test recommendations. The storage outline is present. The behavior is not.

| ID | Capability | Existing implementation | Gap | Priority | Resolution | Confirmation |
|---|---|---|---|---|---|---|
| CI-01 | Proactive PR analysis | `change_analysis` and `change_finding` exist. `analysis_orchestrator.py` and the other change-intelligence modules are empty. `api/app/api/v1/change_intelligence.py` is empty. | A pull request can own many analyses. Nothing creates one. `analyzed_by` is not an employee UUID (T1-06). | High | Implement analysis only after canonical pull requests, files, and reviews can be stored. | Team 3 |
| CI-02 | Intended work versus actual code | `expected_change_scope.description`, `components`, and `files` are text. `task_pr_link` stores a Team 2 `task_id` and a link type. `task_intent_service.py` is empty. | Intent, acceptance criteria, and task description are not columns, and Team 2 has not published them here. | High | Read intent from an approved Team 2 contract. Do not copy task master fields into Team 3 from an assumed schema. | Team 2 |
| CI-03 | Changed-file impact | File rows store path, status, and line counts. Findings store a file path and an optional `component_id`. | No foreign key from finding to changed file. File identity is not unique (CT-04). | High | Map findings after changed-file identity is stable. | Team 3, after D05 |
| CI-04 | Dependency impact | `code_component` and `component_dependency` exist. `dependency_analyzer.py` is empty. | Component path is not unique per repository. Dependency pairs are not unique. No rule joins a changed file path to a component path. | High | Define path matching and whether dependencies can cross repositories before analysis runs. | Team 3 |
| CI-05 | Risk | `change_analysis.risk_level` and finding `severity` are nullable strings. | No allowed scale and no inputs beyond the text already on the PR and files. | Medium | Choose the scale when analysis is specified. Do not invent scores in the schema now. | Team 3 |
| CI-06 | Test recommendations | No dedicated column or table. | See MF-09. | Medium | Decide prose versus a structured recommendation before adding storage. | Team 3 |
| CI-07 | Expected scope | One or more expected rows per PR. Text lists of components and files. | No source system is wired. No uniqueness. | High | Depends on CI-02. | Team 2 and Team 3 |
| CI-08 | Actual scope | Line counts and paths exist on changed files. `actual_change_scope` repeats components and files as text and stores `expansion_percentage`. | Actual scope is not derived from `pr_changed_file`. It is not tied to one expected row (MF-05). Percentage has no definition or range. | High | Define actual scope as an aggregate of changed files, or keep the text row and document that it is hand-entered. Define the percentage formula before writing it. | Team 3 |
| CI-09 | Scope deviation findings | `scope_finding` belongs to one actual scope and stores type, severity, title, description, and file path. | A finding does not point at an expected scope or a changed-file row. | High | Add those links only after MF-05 and changed-file identity are decided. | Team 3 |

## 11. Team 2 dependencies

No Team 2 schema or API contract is present in this repository. These statements are limited to what Team 3 stores and what CT-03's draft mentions.

| ID | Existing implementation | What Team 3 can say | What is unconfirmed | Priority | Resolution | Confirmation |
|---|---|---|---|---|---|---|
| T2-01 | `task_pr_link.task_id` is a required UUID and not a foreign key. `link_type` is a nullable string. | Team 3 can point a pull request at an external task id. | Whether that UUID is Team 2's task id, whether it is immutable, and which link types exist. | High | Do not add a foreign key or a task table. Confirm the identifier before writing links. | Team 2 |
| T2-02 | CT-03 `references.project_id` is not stored. | The draft field is optional and not a task id. | Project, epic, and task hierarchy. | High | Do not map `project_id` onto `task_pr_link.task_id`. | Team 2 and Team 5 |
| T2-03 | `team2_client.py` and `relationship_resolver.py` are empty. | No project or task read exists. | Endpoint, auth, and payload. | High | Wait for Team 2's published contract. | Team 2 |
| T2-04 | Expected scope has a free-text description. | A person could type intent into that column. | Acceptance criteria, task description, and intent fields. | High | Leave those fields in Team 2. Reference them by approved ids. | Team 2 |

`commit_pr_link` correlates a commit with a pull request inside Team 3. It does not correlate either one with a task. Task correlation is only `task_pr_link`.

## 12. Unresolved cross-team decisions

These remain open. This audit does not choose them.

| Decision | Question | Owner | Blocks |
|---|---|---|---|
| Team 1 UUID versus CT-03 opaque string | Is `organization_id` Team 1's UUID, stored as `uuid`, or an opaque string that may differ from that UUID? | Team 1, Team 5, coordinator | T1-01, TN-01 |
| CT03-D01 | Is ingestion `POST /internal/v1/engineering/import` with one entity per request? | Coordinator | Any endpoint |
| CT03-D02 | Which workload identity and organization proof does Team 3 validate? | Team 1 | TN-02 |
| CT03-D03 | Do canonical ids stay UUIDs, what are branch and changed-file external ids, and what does acknowledgment revision contain? | Coordinator | Parent references and idempotency |
| CT03-D04 | Which GitHub authorization mode and read scopes does Team 5 use? | Team 5 | Live retrieval. Team 3 still stores no credentials. |
| CT03-D05 | Stale revision comparison, delete, force-push, `commit.branch_id`, and branch uniqueness. | Team 3, with Team 5 acceptance | Commit insert, branch upsert, stale ignore |
| CT03-D06 | Patch size, redaction, classification, and retention. | Team 3, with Team 5 acceptance | Non-null patch |
| CT03-D07 | Backfill scope and reconciliation schedule. | Team 5 and Team 3 | Historical load. No historical values are invented here. |
| CT03-D08 | HTTP status, error code, and retry limits. | Coordinator | Client behavior |
| CT03-D09 | Builds, workflow runs, and deployments in contract version 1. | Coordinator | DORA and deployment tables |
| CT03-D10 | Team 3 read APIs for Teams 4 and 5. | Team 3 | Downstream reads |
| Durable receipt | Where `receipt_id`, `delivery_id`, and the request fingerprint are stored, and when `applied`, `duplicate`, and `ignored_stale` may be returned. | Coordinator | Safe retries |
| T1-Q GitHub handle | Does Team 3 store the login, or does Team 1 add a column later? | Team 1 and Team 3 | T1-05 |
| T1-Q sync | Poll employees or receive a webhook. | Team 1 and Team 3 | Personnel refresh. Neither client exists. |
| T1-Q multiple organizations | One person can have a distinct `employee_id` per organization. | Team 1 | Mapping must be scoped by organization |
| Team 2 identifiers | Task, project, and epic ids, plus intent and acceptance criteria. | Team 2 | T2-01 through T2-04 |
| Metric units | Unit of `time_to_first_review` and `time_to_merge`, and whether metric rows are one per PR. | Team 3 | EM-01, EM-02, IX-04 |
| Attribution | Current department lookup versus a point-in-time UUID snapshot. | Team 1 and Team 3 | T1-02 |

Draft required-field nullability, closed enum sets, author inner-field nullability, and date-times without an offset are also unapproved. `eng001_0003` was not created. Nullable CT-03 columns stay nullable until a real precheck shows zero nulls and the required set is approved.

## 13. Prioritized remediation plan

No implementation follows from this audit. The sequence below is the order that avoids locking an unapproved contract into the schema.

1. **Close the identifier conflict.** Decide T1-01 before any further change to `organization_id`. Do not convert the column to UUID, and do not leave a permanent string, until Team 1, Team 5, and the coordinator sign the same rule.
2. **Close the CT-03 gate.** D01, D02, D03, D05, D06, D08, and durable receipt semantics stay blocking for an endpoint, a receipt store, revision ordering, branch uniqueness, commit branch changes, delete, and patch text. The readiness checklist is the working list.
3. **Confirm Team 2 only where correlation needs it.** Obtain the task identifier and, separately, whatever intent fields Mode A is allowed to read. Do not design those tables in Team 3.
4. **Team 3 physical work that does not change the wire contract,** after this audit is approved: foreign-key indexes (IX-01); a written unit for the existing metric integers (MF-11); a cardinality decision for metric and link rows (IX-04). These do not require another team's schema.
5. **Schema that waits on step 2.** Same-repository check for commit and branch (IX-05). Branch and changed-file uniqueness (IX-02). Receipt and revision storage (CT-02). Patch column only if D06 allows text (CT-06). `NOT NULL` only after a zero-null precheck (IX-07).
6. **Personnel mapping after steps 1 and 4's data exists.** Document that `created_by`, `merged_by`, and `reviewer_id` store `employee_id`. Add a committer-identity structure only under T1-03. Do not copy employees, departments, teams, users, or roles.
7. **Calculators after rows can be ingested.** PR cycle time and review timing first (EM-01, EM-02). Churn from provider counts (EM-03). Commit activity after the branch rule (EM-04).
8. **Change intelligence after canonical files and an approved Team 2 intent source exist.** Pair expected and actual scope only under MF-05. Keep findings on the current tables until file identity is unique.
9. **DORA and read APIs last.** They wait on D09, incident ownership, and D10.

### What Team 3 can do without another team's schema

- Keep the 17 tables and the empty build and deployment modules.
- Add foreign-key indexes.
- Decide metric units and whether `pr_metrics` is one row per pull request.
- Continue draft fixture and field-mapping tests. Those tests already exist and pass.
- Refuse patch text, stale overwrite, and delete until the CT-03 decisions exist.

### What requires confirmation before Team 3 changes the canonical model

| Party | Decision Team 3 needs |
|---|---|
| Team 1 | Organization id type, `employee_id` versus `user_id`, unmapped-author rule, inactive-employee retention, GitHub login ownership, and the absence of department and team history. |
| Team 2 | Task id contract and any intent or acceptance-criteria fields Mode A may read. |
| Team 5 | CT-03 route, external ids, parent ids, revision, delivery, retry, and patch transport. |
| Project coordinator | Integration direction, the UUID-versus-opaque-string conflict, workload identity, error matrix, and whether deployments are in the first contract version. |

Team 3 should not start that implementation until this audit is approved.
