# Team 3 canonical data model

Date: 2026-11-02. This document describes the SQLAlchemy model and Alembic revisions `eng001_0001` through `eng001_0008`. It is the Team 3 canonical data model (CDM).

The live Neon database `neondb` was last verified at `eng001_0002` and has not been upgraded by this document. The authoritative shape is the model in code, including `contributor_identity`, `commit_branch`, `ingestion_receipt`, `build`, `build_commit`, `build_pull_request`, and `deployment`.

The design review in `api/docs/team3-canonical-data-model-design-review.md` settles five readings of this model. They do not add columns. `commit_branch` is the only authoritative commit and branch membership. `task_pr_link` stores `task_id` only. `analyzed_by` stays an opaque string. Metric rows are snapshots and are not unique per pull request. Expected and actual scope stay unlinked until a later revision.

CT-03 version 0.1 remains a draft. Its requirements are approved. Its endpoint, authentication, and wire rules are not an approved contract. Team 2 input used here is the Project and Task Management response supplied for this CDM: UUID `project_id` and `task_id`, subtasks through `parent_task_id`, no Epic, Sprint, or Milestone entities, `employee_id` rather than `user_id`, and task context read from Team 2 APIs. No Team 2 schema file is in this repository, and no Team 2 API path is invented here.

Labels used below:

| Label | Meaning |
|---|---|
| Implemented | Present in the current SQLAlchemy models |
| Not stored | Discussed by a contract or response, and absent from Team 3 tables |
| External | Owned by another team and referenced by UUID or opaque string, with no database foreign key |

## 1. Purpose and scope

Team 3 stores canonical engineering activity and the analysis Team 3 computes from it. The model supports:

- Repository, branch, commit, pull request, changed file, and review records.
- Optional mapping from a GitHub contributor to a Team 1 employee.
- Optional correlation from a pull request to a Team 2 task.
- Stored productivity measures and change-intelligence results.
- A delivery receipt so the same organization, connection, and delivery id is written once.

The model does not store Team 1's organization master, Team 2's task master, Team 5's GitHub credentials, patch text, or incident links. Canonical build and deployment rows are stored. Team 5 has no approved payload for those rows, and Team 4 service, incident, and RCA records are not stored.

## 2. Team ownership and system boundaries

| Data | Owner | Team 3 holds |
|---|---|---|
| Organization, department, team, employee, user, role | Team 1 | UUID values only. `user_id` is not stored. Business codes are not stored. |
| Project, task, subtask, description, notes, activities | Team 2 | `task_pr_link.task_id` only. Task text stays in Team 2. |
| GitHub connection, credentials, webhooks, retrieval, retries | Team 5 | Provider ids as strings, plus `ingestion_receipt` after a delivery is accepted for storage |
| Canonical engineering rows, metrics, change intelligence, task-to-PR links, receipts, builds, deployments | Team 3 | The 24 tables in this document |

Team 1's contract asks Team 3 to store its UUIDs as foreign keys. The implemented model stores those UUIDs and does not declare a PostgreSQL foreign key into Team 1. The databases are separate, and cross-team database access is outside Team 3's boundary. The same rule applies to Team 2.

There is no Epic, Sprint, or Milestone table. A subtask is a Team 2 task whose `parent_task_id` lives in Team 2. Team 3 can correlate that task's UUID. It does not store the parent pointer.

## 3. Entity catalogue

Twenty-four tables. Seventeen came from the engineering ERD. Three were added in Phase 1. Four were added in `eng001_0008` for canonical builds and deployments.

| Table | Model | Status | Role |
|---|---|---|---|
| `repository` | `Repository` | Implemented | One Git repository in an organization |
| `branch` | `Branch` | Implemented | A named branch in a repository |
| `commit` | `Commit` | Implemented | A commit object in a repository |
| `pull_request` | `PullRequest` | Implemented | A pull request in a repository |
| `pr_changed_file` | `PrChangedFile` | Implemented | One current file row on a pull request |
| `pr_review` | `PrReview` | Implemented | One review on a pull request |
| `contributor_identity` | `ContributorIdentity` | Implemented | GitHub identity and optional Team 1 employee |
| `commit_branch` | `CommitBranch` | Implemented | Many-to-many commit and branch membership |
| `commit_pr_link` | `CommitPrLink` | Implemented | Many-to-many commit and pull request |
| `task_pr_link` | `TaskPrLink` | Implemented | Team 2 task correlated to a pull request |
| `code_component` | `CodeComponent` | Implemented | A named component in a repository |
| `component_dependency` | `ComponentDependency` | Implemented | A dependency between two components |
| `pr_metrics` | `PrMetrics` | Implemented | Integer measures for a pull request |
| `review_metrics` | `ReviewMetrics` | Implemented | Reviewer time and comment count |
| `change_analysis` | `ChangeAnalysis` | Implemented | One analysis of a pull request |
| `change_finding` | `ChangeFinding` | Implemented | A finding on an analysis |
| `expected_change_scope` | `ExpectedChangeScope` | Implemented | Text description of expected scope |
| `actual_change_scope` | `ActualChangeScope` | Implemented | Text description of observed scope |
| `scope_finding` | `ScopeFinding` | Implemented | A finding on an actual scope |
| `ingestion_receipt` | `IngestionReceipt` | Implemented | One stored delivery |
| `build` | `Build` | Implemented | One build in a repository |
| `build_commit` | `BuildCommit` | Implemented | Many-to-many build and commit |
| `build_pull_request` | `BuildPullRequest` | Implemented | Many-to-many build and pull request |
| `deployment` | `Deployment` | Implemented | One deployment in a repository |

Not implemented, and not part of this CDM: `deployment_metrics`, `incident_pr_link`, service, incident, RCA, Epic, Sprint, Milestone, and any Team 1 or Team 2 master table. No Team 5 build or deployment payload is defined.

Primary keys are UUIDs generated in the application with `uuid4`. The database has no UUID default. Bookkeeping `created_at` and `updated_at` are `timestamp` without time zone and are nullable. Provider event times are `timestamptz` and nullable. String lengths are storage widths, not an approved CT-03 limit. There are no enum check constraints.

## 4. Entity attributes

### `repository`

| Column | Type | Null | Description |
|---|---|---|---|
| `repository_id` | uuid | No | Primary key |
| `organization_id` | uuid | Yes | Team 1 organization. No foreign key |
| `provider_repository_id` | varchar(255) | Yes | Provider repository id |
| `owner_login` | varchar(255) | Yes | Provider owner login |
| `name` | varchar(255) | Yes | Repository name |
| `full_name` | varchar(255) | Yes | `owner/name` style name |
| `provider` | varchar(50) | Yes | Provider name, such as `github` |
| `url` | varchar(500) | Yes | Provider HTML URL. CT-03 draft calls this `html_url` |
| `default_branch` | varchar(100) | Yes | Default branch name, not a foreign key |
| `visibility` | varchar(50) | Yes | Provider visibility string |
| `archived` | boolean | Yes | Provider archived flag |
| `disabled` | boolean | Yes | Provider disabled flag |
| `is_active` | boolean | Yes | Team 3 active flag |
| `provider_created_at` | timestamptz | Yes | Provider creation time |
| `provider_updated_at` | timestamptz | Yes | Provider update time |
| `last_applied_source_revision` | text | Yes | Last applied revision text. Not an order key |
| `created_at` | timestamp | Yes | Team 3 bookkeeping |
| `updated_at` | timestamp | Yes | Team 3 bookkeeping |

### `branch`

| Column | Type | Null | Description |
|---|---|---|---|
| `branch_id` | uuid | No | Primary key |
| `repository_id` | uuid | No | Foreign key to `repository` |
| `name` | varchar(255) | Yes | Branch name. Unique per repository when present |
| `is_default` | boolean | Yes | Default-branch flag |
| `last_commit_sha` | varchar(100) | Yes | Head SHA string. Not a foreign key to `commit` |
| `protected` | boolean | Yes | Provider protection flag |
| `provider_updated_at` | timestamptz | Yes | Provider update time |
| `last_applied_source_revision` | text | Yes | Last applied revision text |
| `created_at`, `updated_at` | timestamp | Yes | Bookkeeping |

### `commit`

| Column | Type | Null | Description |
|---|---|---|---|
| `commit_id` | uuid | No | Primary key |
| `repository_id` | uuid | No | Foreign key to `repository` |
| `branch_id` | uuid | Yes | Optional foreign key to `branch`. Not exclusive membership |
| `author_contributor_identity_id` | uuid | Yes | Foreign key to `contributor_identity` |
| `committer_contributor_identity_id` | uuid | Yes | Foreign key to `contributor_identity` |
| `sha` | varchar(100) | Yes | Commit SHA. Unique per repository when the constraint can see it |
| `parent_shas` | json | Yes | Parent SHA list |
| `message` | text | Yes | Commit message |
| `author_name`, `author_email` | varchar(255) | Yes | Git author |
| `author_provider_user_id` | varchar(255) | Yes | Provider user id, not an employee UUID |
| `committer_name`, `committer_email` | varchar(255) | Yes | Git committer |
| `committer_provider_user_id` | varchar(255) | Yes | Provider user id |
| `html_url` | text | Yes | Provider URL |
| `authored_at`, `committed_at` | timestamptz | Yes | Provider times |
| `last_applied_source_revision` | text | Yes | Last applied revision text |
| `created_at` | timestamp | Yes | Bookkeeping. No `updated_at` |

### `pull_request`

| Column | Type | Null | Description |
|---|---|---|---|
| `pr_id` | uuid | No | Primary key |
| `repository_id` | uuid | No | Foreign key to `repository` |
| `provider_pull_request_id` | varchar(255) | Yes | Provider pull request id |
| `number` | integer | Yes | Provider number. Not unique |
| `source_branch`, `target_branch` | varchar(255) | Yes | Branch names. Not foreign keys |
| `title` | varchar(500) | Yes | Title |
| `description` | text | Yes | Body. The CT-03 draft calls this `body` |
| `state` | varchar(50) | Yes | Provider state string |
| `draft` | boolean | Yes | Draft flag |
| `head_sha`, `base_sha`, `merge_commit_sha` | varchar(100) | Yes | SHA strings. Not foreign keys |
| `html_url` | text | Yes | Provider URL |
| `created_by` | uuid | Yes | Team 1 `employee_id` slot. No foreign key |
| `author_external_id` | varchar(255) | Yes | Provider user id |
| `author_contributor_identity_id` | uuid | Yes | Foreign key to `contributor_identity` |
| `merged_by` | uuid | Yes | Team 1 `employee_id` slot. No foreign key |
| `provider_created_at`, `provider_updated_at`, `closed_at`, `merged_at` | timestamptz | Yes | Provider times |
| `last_applied_source_revision` | text | Yes | Last applied revision text |
| `created_at`, `updated_at` | timestamp | Yes | Bookkeeping |

`project_id` and `task_id` are not columns on this table.

### `pr_changed_file`

| Column | Type | Null | Description |
|---|---|---|---|
| `pr_file_id` | uuid | No | Primary key |
| `pr_id` | uuid | No | Foreign key to `pull_request` |
| `file_path` | varchar(500) | Yes | Current path. Unique per pull request when present |
| `previous_path` | varchar(500) | Yes | Previous path |
| `status` | varchar(50) | Yes | Provider file status string |
| `patch_availability` | varchar(50) | Yes | Availability only. Patch text is not stored |
| `additions`, `deletions`, `changes` | integer | Yes | Counts |
| `is_important` | boolean | Yes | Team 3 flag |
| `last_applied_source_revision` | text | Yes | Last applied revision text |
| `created_at` | timestamp | Yes | Bookkeeping |

### `pr_review`

| Column | Type | Null | Description |
|---|---|---|---|
| `review_id` | uuid | No | Primary key |
| `pr_id` | uuid | No | Foreign key to `pull_request` |
| `provider_review_id` | varchar(255) | Yes | Provider review id |
| `reviewer_id` | uuid | Yes | Team 1 `employee_id` slot. No foreign key |
| `reviewer_external_id` | varchar(255) | Yes | Provider user id |
| `reviewer_contributor_identity_id` | uuid | Yes | Foreign key to `contributor_identity` |
| `state` | varchar(50) | Yes | Provider review state |
| `comments` | text | Yes | Review body. The CT-03 draft calls this `body` |
| `commit_sha` | varchar(100) | Yes | Reviewed SHA. Not a foreign key |
| `html_url` | text | Yes | Provider URL |
| `submitted_at` | timestamptz | Yes | Provider submission time |
| `last_applied_source_revision` | text | Yes | Last applied revision text |
| `created_at` | timestamp | Yes | Bookkeeping |

### `contributor_identity`

| Column | Type | Null | Description |
|---|---|---|---|
| `contributor_identity_id` | uuid | No | Primary key |
| `organization_id` | uuid | No | Team 1 organization. No foreign key |
| `employee_id` | uuid | Yes | Team 1 employee. Null means unmapped |
| `department_id` | uuid | Yes | Optional Team 1 department snapshot |
| `team_id` | uuid | Yes | Optional Team 1 team snapshot |
| `provider` | varchar(50) | No | Provider name |
| `provider_user_id` | varchar(255) | Yes | Provider user id |
| `github_login` | varchar(255) | Yes | Login. Team 1 does not store it |
| `display_name` | varchar(255) | Yes | Display name |
| `email` | varchar(255) | Yes | Email used for mapping context |
| `created_at`, `updated_at` | timestamp | Yes | Bookkeeping |

`user_id` is not a column.

### `commit_branch`

| Column | Type | Null | Description |
|---|---|---|---|
| `commit_branch_id` | uuid | No | Primary key |
| `commit_id` | uuid | No | Foreign key to `commit` |
| `branch_id` | uuid | No | Foreign key to `branch` |
| `created_at` | timestamp | Yes | Bookkeeping |

### `commit_pr_link`

| Column | Type | Null | Description |
|---|---|---|---|
| `link_id` | uuid | No | Primary key |
| `commit_id` | uuid | No | Foreign key to `commit` |
| `pr_id` | uuid | No | Foreign key to `pull_request` |
| `created_at` | timestamp | Yes | Bookkeeping |

There is no `task_pr_link_id`.

### `task_pr_link`

| Column | Type | Null | Description |
|---|---|---|---|
| `link_id` | uuid | No | Primary key |
| `task_id` | uuid | No | Team 2 task UUID. No foreign key |
| `pr_id` | uuid | No | Foreign key to `pull_request` |
| `link_type` | varchar(50) | Yes | Unconstrained label |
| `created_by` | uuid | Yes | Team 1 `employee_id` slot. No foreign key |
| `created_at` | timestamp | Yes | Bookkeeping |

Verified: this table stores `task_id`. It does not store `project_id` or `parent_task_id`. The pair `(task_id, pr_id)` is not unique.

### `code_component` and `component_dependency`

| Table | Column | Type | Null | Description |
|---|---|---|---|---|
| `code_component` | `component_id` | uuid | No | Primary key |
| `code_component` | `repository_id` | uuid | No | Foreign key to `repository` |
| `code_component` | `name` | varchar(255) | Yes | Name |
| `code_component` | `path` | varchar(500) | Yes | Path. Not unique |
| `code_component` | `type` | varchar(50) | Yes | Component type string |
| `code_component` | `description` | text | Yes | Description |
| `code_component` | `created_at`, `updated_at` | timestamp | Yes | Bookkeeping |
| `component_dependency` | `dependency_id` | uuid | No | Primary key |
| `component_dependency` | `component_id` | uuid | No | Foreign key to the dependent component |
| `component_dependency` | `depends_on_component_id` | uuid | No | Foreign key to the dependency |
| `component_dependency` | `dependency_type` | varchar(50) | Yes | Type string |
| `component_dependency` | `created_at` | timestamp | Yes | Bookkeeping |

The dependency pair is not unique. Nothing in the schema stops a component from depending on itself, or from depending on a component in another repository.

### `pr_metrics` and `review_metrics`

| Table | Column | Type | Null | Description |
|---|---|---|---|---|
| `pr_metrics` | `pr_metric_id` | uuid | No | Primary key |
| `pr_metrics` | `pr_id` | uuid | No | Foreign key. Not unique |
| `pr_metrics` | `time_to_first_review` | integer | Yes | Duration whose unit is not named |
| `pr_metrics` | `time_to_merge` | integer | Yes | Duration whose unit is not named |
| `pr_metrics` | `review_count`, `change_size`, `files_changed`, `additions`, `deletions` | integer | Yes | Counts |
| `pr_metrics` | `created_at` | timestamp | Yes | Bookkeeping |
| `review_metrics` | `review_metric_id` | uuid | No | Primary key |
| `review_metrics` | `pr_id` | uuid | No | Foreign key. Not tied to `pr_review.review_id` |
| `review_metrics` | `reviewer_id` | uuid | Yes | Team 1 `employee_id` slot. No foreign key |
| `review_metrics` | `review_time_minutes` | integer | Yes | Minutes |
| `review_metrics` | `comments_count` | integer | Yes | Count |
| `review_metrics` | `created_at` | timestamp | Yes | Bookkeeping |

### Change intelligence

| Table | Column | Type | Null | Description |
|---|---|---|---|---|
| `change_analysis` | `analysis_id` | uuid | No | Primary key |
| `change_analysis` | `pr_id` | uuid | No | Foreign key |
| `change_analysis` | `analyzed_by` | varchar(50) | Yes | Free string. Not an employee UUID |
| `change_analysis` | `summary` | text | Yes | Summary |
| `change_analysis` | `risk_level` | varchar(50) | Yes | Risk string |
| `change_analysis` | `changed_components` | text | Yes | Text, not component foreign keys |
| `change_analysis` | `impact_scope` | varchar(50) | Yes | Scope string |
| `change_analysis` | `created_at` | timestamp | Yes | Bookkeeping |
| `change_finding` | `finding_id` | uuid | No | Primary key |
| `change_finding` | `analysis_id` | uuid | No | Foreign key |
| `change_finding` | `type`, `severity` | varchar(50) | Yes | Strings |
| `change_finding` | `title` | varchar(255) | Yes | Title |
| `change_finding` | `description` | text | Yes | Description |
| `change_finding` | `file_path` | varchar(500) | Yes | Path string. Not a foreign key to `pr_changed_file` |
| `change_finding` | `line_number` | integer | Yes | Line |
| `change_finding` | `component_id` | uuid | Yes | Optional foreign key to `code_component` |
| `change_finding` | `created_at` | timestamp | Yes | Bookkeeping |
| `expected_change_scope` | `scope_id` | uuid | No | Primary key |
| `expected_change_scope` | `pr_id` | uuid | No | Foreign key |
| `expected_change_scope` | `components`, `files`, `description` | text | Yes | Unstructured text |
| `expected_change_scope` | `created_at` | timestamp | Yes | Bookkeeping |
| `actual_change_scope` | `actual_scope_id` | uuid | No | Primary key |
| `actual_change_scope` | `pr_id` | uuid | No | Foreign key |
| `actual_change_scope` | `components`, `files` | text | Yes | Unstructured text |
| `actual_change_scope` | `expansion_percentage` | numeric(5,2) | Yes | No range check |
| `actual_change_scope` | `created_at` | timestamp | Yes | Bookkeeping |
| `scope_finding` | `scope_finding_id` | uuid | No | Primary key |
| `scope_finding` | `actual_scope_id` | uuid | No | Foreign key |
| `scope_finding` | `type`, `severity` | varchar(50) | Yes | Strings |
| `scope_finding` | `title` | varchar(255) | Yes | Title |
| `scope_finding` | `description` | text | Yes | Description |
| `scope_finding` | `file_path` | varchar(500) | Yes | Path string |
| `scope_finding` | `created_at` | timestamp | Yes | Bookkeeping |

`expected_change_scope` has no `task_id`. `actual_change_scope` has no `expected_scope_id`. The design review proposes those as nullable future columns so an expectation can cite an optional task and an observation can cite the expectation it is compared with. They are not in the schema. Task text stays in Team 2.

### `build`

| Column | Type | Null | Description |
|---|---|---|---|
| `build_id` | uuid | No | Primary key. Not a vendor id |
| `repository_id` | uuid | No | Foreign key. ON DELETE NO ACTION |
| `provider` | varchar(50) | Yes | Vendor name. Not a Team 5 contract field |
| `provider_build_id` | varchar(255) | Yes | Vendor id. Requires `provider` when set |
| `status` | varchar(50) | Yes | Open lifecycle string. No allowed-value list |
| `started_at`, `finished_at` | timestamptz | Yes | Lifecycle times when a writer supplies them |
| `url` | text | Yes | Vendor URL |
| `created_at`, `updated_at` | timestamp | Yes | Bookkeeping |

### `build_commit`

| Column | Type | Null | Description |
|---|---|---|---|
| `build_commit_id` | uuid | No | Primary key |
| `build_id` | uuid | No | Foreign key. ON DELETE NO ACTION |
| `commit_id` | uuid | No | Foreign key. ON DELETE NO ACTION |
| `created_at` | timestamp | Yes | Bookkeeping |

The commit and the build must belong to the same repository. The ORM rejects a mismatch. A raw SQL insert does not run that check.

### `build_pull_request`

| Column | Type | Null | Description |
|---|---|---|---|
| `build_pull_request_id` | uuid | No | Primary key |
| `build_id` | uuid | No | Foreign key. ON DELETE NO ACTION |
| `pr_id` | uuid | No | Foreign key. ON DELETE NO ACTION |
| `created_at` | timestamp | Yes | Bookkeeping |

The pull request and the build must belong to the same repository. The ORM rejects a mismatch.

### `deployment`

| Column | Type | Null | Description |
|---|---|---|---|
| `deployment_id` | uuid | No | Primary key. Not a vendor id |
| `repository_id` | uuid | No | Foreign key. ON DELETE NO ACTION |
| `build_id` | uuid | Yes | Optional foreign key. Not unique. ON DELETE NO ACTION |
| `commit_id` | uuid | Yes | Optional foreign key. Not unique. ON DELETE NO ACTION |
| `provider` | varchar(50) | Yes | Vendor name |
| `provider_deployment_id` | varchar(255) | Yes | Vendor id. Requires `provider` when set |
| `environment_name` | varchar(255) | Yes | Environment label. Not a service row |
| `status` | varchar(50) | Yes | Open lifecycle string. No allowed-value list |
| `started_at`, `finished_at` | timestamptz | Yes | Lifecycle times when a writer supplies them |
| `url` | text | Yes | Vendor URL |
| `created_at`, `updated_at` | timestamp | Yes | Bookkeeping |

When `build_id` or `commit_id` is set, that row must belong to `repository_id`. The ORM rejects a mismatch. The deployment commit is not required to be one of the build's commits. There is no `service_id`, `incident_id`, or `pr_id`.

### `ingestion_receipt`

| Column | Type | Null | Description |
|---|---|---|---|
| `receipt_id` | uuid | No | Primary key |
| `organization_id` | uuid | No | Team 1 organization. No foreign key |
| `connection_id` | varchar(255) | No | Team 5 connection reference |
| `delivery_id` | varchar(255) | No | Stable id for one delivery attempt family |
| `fingerprint` | varchar(255) | No | Opaque payload fingerprint |
| `entity_type` | varchar(50) | No | Entity name string |
| `operation` | varchar(50) | No | Operation string as stored |
| `status` | varchar(50) | No | Status string as stored |
| `canonical_id` | uuid | Yes | Team 3 primary key that was written or matched. Not a foreign key |
| `correlation_id` | varchar(255) | Yes | Caller correlation id |
| `source_revision` | text | Yes | Revision text from the delivery. Not an order key |
| `observed_at`, `sent_at` | timestamptz | Yes | Envelope times |
| `created_at` | timestamp | Yes | When Team 3 stored the receipt |

## 5. Primary keys and foreign keys

Every primary key is a single UUID column. Foreign keys point only at Team 3 tables. Revisions through `eng001_0007` omit `ON DELETE`, which PostgreSQL treats as `NO ACTION`. `eng001_0008` states `ON DELETE NO ACTION` on every new foreign key. A parent row is not deleted while a child references it. Nothing cascades, and no foreign key uses `SET NULL`.

| From | Column | To |
|---|---|---|
| `branch` | `repository_id` | `repository.repository_id` |
| `commit` | `repository_id` | `repository.repository_id` |
| `commit` | `branch_id` | `branch.branch_id` |
| `commit` | `author_contributor_identity_id` | `contributor_identity.contributor_identity_id` |
| `commit` | `committer_contributor_identity_id` | `contributor_identity.contributor_identity_id` |
| `pull_request` | `repository_id` | `repository.repository_id` |
| `pull_request` | `author_contributor_identity_id` | `contributor_identity.contributor_identity_id` |
| `pr_changed_file` | `pr_id` | `pull_request.pr_id` |
| `pr_review` | `pr_id` | `pull_request.pr_id` |
| `pr_review` | `reviewer_contributor_identity_id` | `contributor_identity.contributor_identity_id` |
| `commit_branch` | `commit_id` | `commit.commit_id` |
| `commit_branch` | `branch_id` | `branch.branch_id` |
| `commit_pr_link` | `commit_id` | `commit.commit_id` |
| `commit_pr_link` | `pr_id` | `pull_request.pr_id` |
| `task_pr_link` | `pr_id` | `pull_request.pr_id` |
| `code_component` | `repository_id` | `repository.repository_id` |
| `component_dependency` | `component_id` | `code_component.component_id` |
| `component_dependency` | `depends_on_component_id` | `code_component.component_id` |
| `pr_metrics` | `pr_id` | `pull_request.pr_id` |
| `review_metrics` | `pr_id` | `pull_request.pr_id` |
| `change_analysis` | `pr_id` | `pull_request.pr_id` |
| `change_finding` | `analysis_id` | `change_analysis.analysis_id` |
| `change_finding` | `component_id` | `code_component.component_id` |
| `expected_change_scope` | `pr_id` | `pull_request.pr_id` |
| `actual_change_scope` | `pr_id` | `pull_request.pr_id` |
| `scope_finding` | `actual_scope_id` | `actual_change_scope.actual_scope_id` |
| `build` | `repository_id` | `repository.repository_id` |
| `build_commit` | `build_id` | `build.build_id` |
| `build_commit` | `commit_id` | `commit.commit_id` |
| `build_pull_request` | `build_id` | `build.build_id` |
| `build_pull_request` | `pr_id` | `pull_request.pr_id` |
| `deployment` | `repository_id` | `repository.repository_id` |
| `deployment` | `build_id` | `build.build_id` |
| `deployment` | `commit_id` | `commit.commit_id` |

UUID columns that are not foreign keys: `repository.organization_id`, `contributor_identity.organization_id`, `contributor_identity.employee_id`, `contributor_identity.department_id`, `contributor_identity.team_id`, `pull_request.created_by`, `pull_request.merged_by`, `pr_review.reviewer_id`, `review_metrics.reviewer_id`, `task_pr_link.task_id`, `task_pr_link.created_by`, `ingestion_receipt.organization_id`, `ingestion_receipt.canonical_id`.

## 6. External identifiers and provider identifiers

Internal primary keys are UUIDs. Provider identifiers are strings and are never stored in those primary-key columns.

| Provider or external string | Column | Distinct from |
|---|---|---|
| GitHub repository id | `repository.provider_repository_id` | `repository_id` |
| GitHub pull request id | `pull_request.provider_pull_request_id` | `pr_id` |
| GitHub review id | `pr_review.provider_review_id` | `review_id` |
| Commit SHA | `commit.sha` and the SHA strings on pull requests, reviews, and branches | `commit_id` |
| GitHub user id | `author_provider_user_id`, `committer_provider_user_id`, `author_external_id`, `reviewer_external_id`, `contributor_identity.provider_user_id` | `employee_id`, `created_by`, `merged_by`, `reviewer_id` |
| Team 5 connection | `ingestion_receipt.connection_id` | `organization_id` |
| Delivery id | `ingestion_receipt.delivery_id` | `receipt_id` |
| Build vendor id | `build.provider_build_id` | `build_id` |
| Deployment vendor id | `deployment.provider_deployment_id` | `deployment_id` |

`ingestion_receipt.canonical_id` is an internal UUID copied from a Team 3 primary key. It is not a provider id and not a foreign key.

CT-03 draft examples such as `org-example-01` and `repository-example-01` are not UUID primary keys. The implemented `organization_id` columns reject a non-UUID. Those examples remain draft fixtures.

## 7. Relationships and cardinality

| Relationship | Cardinality | Enforced by |
|---|---|---|
| Repository to branch, commit, pull request, component | One to many | Foreign key, required child side |
| Branch to commit through `commit.branch_id` | At most one branch | Leftover nullable foreign key. Not authoritative membership |
| Commit to branch through `commit_branch` | Many to many | Authoritative. Two required foreign keys. Unique pair |
| Commit to pull request | Many to many | `commit_pr_link`, unique pair |
| Pull request to changed file, review, task link, metrics, review metrics, analysis, expected scope, actual scope | One to many | Foreign key |
| Analysis to finding | One to many | Foreign key |
| Finding to component | Many to zero or one | Nullable foreign key |
| Component to dependency | Many to many | Two foreign keys. Pair not unique |
| Actual scope to scope finding | One to many | Foreign key |
| Expected scope to actual scope | None | No column links them |
| Contributor to authored commits, committed commits, authored pull requests, reviews | Zero or one to many | Nullable foreign keys |
| Receipt to a canonical row | None in the database | `canonical_id` is polymorphic and unconstrained |
| Task to pull request | Many links allowed | `task_id` plus foreign key on `pr_id`. Pair not unique |
| Project to any Team 3 row | None | `project_id` is not stored |
| Repository to build and deployment | One to many | Required foreign key |
| Build to commit | Many to many | `build_commit`, unique pair. Same repository |
| Build to pull request | Many to many | `build_pull_request`, unique pair. Same repository |
| Build to deployment | One to many, optional | Nullable `deployment.build_id`. Not unique |
| Commit to deployment | One to many, optional | Nullable `deployment.commit_id`. Not unique |
| Deployment to pull request | None directly | Through a build link or `commit_pr_link` |

`commit.repository_id` and `commit.branch_id` are not required to refer to the same repository. `pull_request.source_branch` and `target_branch` are not required to match a `branch` row.

## 8. Organization, employee, department, and team references

| Reference | Where stored | Required | Foreign key |
|---|---|---|---|
| `organization_id` | `repository`, `contributor_identity`, `ingestion_receipt` | Required on the contributor and the receipt. Optional on the repository | No |
| `employee_id` | `contributor_identity.employee_id` | Optional | No |
| Employee UUID under another name | `pull_request.created_by`, `pull_request.merged_by`, `pr_review.reviewer_id`, `review_metrics.reviewer_id`, `task_pr_link.created_by` | Optional | No |
| `department_id` | `contributor_identity` only | Optional | No |
| `team_id` | `contributor_identity` only | Optional | No |

Verified: `employee_id`, `department_id`, and `team_id` are optional UUID references. They exist only on `contributor_identity`. `user_id` is not stored. Team 1 employee status is not stored, so an inactive employee UUID can remain. Team 1 does not keep a department or team transfer history, and Team 3 does not either. A department or team value on a contributor row is a snapshot, not a master record.

`change_analysis.analyzed_by` is `varchar(50)`. It is an opaque producer label. It is not an `employee_id`, and it is not converted to one. Service and AI actor kinds are not modeled.

## 9. Repository, branch, commit, pull request, changed file, and review

A repository optionally names its Team 1 organization. Branches, commits, and pull requests belong to one repository. Changed files and reviews belong to one pull request.

Identity implemented for ingestion:

| Entity | Identity |
|---|---|
| Repository | `(organization_id, provider, provider_repository_id)` and `(organization_id, full_name)` |
| Branch | `(repository_id, name)` when `name` is not null |
| Commit | `(repository_id, sha)` |
| Pull request | `(repository_id, provider_pull_request_id)` |
| Changed file | `(pr_id, file_path)` when `file_path` is not null |
| Review | `(pr_id, provider_review_id)` |

`pull_request.number` is not an identity. Branch and changed-file composite external ids from the CT-03 draft are not columns. The draft field renames that the models keep are `url`, `description`, `file_path`, `comments`, and `last_commit_sha`.

## 10. Contributor identity mapping

`contributor_identity` is Team 3's map. One row is one provider user inside one organization. `employee_id` null is a valid unmapped GitHub contributor. When `provider_user_id` is present, `(organization_id, provider, provider_user_id)` is unique. Two rows with a null provider user id are allowed. Email is not unique.

Commit author and committer, pull-request author, and review reviewer can each point at a contributor row. The provider user string remains on the engineering row as well. `created_by`, `merged_by`, and `reviewer_id` are separate employee UUID slots. Writing a provider user string into those slots is not part of the model.

## 11. Commit-to-branch and commit-to-PR relationships

Verified: `commit_branch` is many-to-many. `commit_id` is not unique in that table. `branch_id` is not unique in that table. The unique key is the pair. One commit can therefore appear on many branches, and one branch can contain many commits.

`commit_branch` is the authoritative membership. `commit.branch_id` is a leftover nullable pointer and is not a second definition of membership. While the column remains, a non-null value must have a matching `commit_branch` row, and that branch must belong to the commit's repository. Other membership rows remain valid. A null pointer with any number of membership rows is valid. Readers use `commit_branch`.

`commit_pr_link` is many-to-many with a unique `(commit_id, pr_id)`. A pull request's `head_sha`, `base_sha`, and `merge_commit_sha` do not create this link by themselves.

## 12. Project and task correlation

Team 2 identifiers in the available response are UUIDs. Team 3 owns the correlation between a task and a pull request. Team 3 reads task content from Team 2 APIs.

| Team 2 concept | Team 3 |
|---|---|
| `task_id` | Implemented on `task_pr_link.task_id`, required UUID, no foreign key |
| `project_id` | Not stored |
| `parent_task_id` | Not stored. A subtask is correlated by using that subtask's `task_id` |
| Description, notes, activities | Not stored. Read from Team 2 when a consumer needs context |
| Acceptance criteria and implementation scope | Not stored. The response says these are not a structured contract |
| Task event history | Not stored. The response says history is not complete event sourcing |
| Epic, Sprint, Milestone | Not modeled |

`project_id` is not on `task_pr_link` and is not on `pull_request`. The design review keeps it that way. Every task belongs to one project in Team 2, and that project is read through the Team 2 API with `task_id`. A stored `project_id` would copy Team 2 and can become stale. `parent_task_id` stays in Team 2.

A pull request can exist with no task link. GitHub ingestion does not create `task_pr_link`. The link row is how Team 3 records correlation when a `task_id` is supplied.

## 13. Engineering productivity metrics

Implemented storage is `pr_metrics` and `review_metrics`. Both hang off `pull_request` and allow many rows per pull request. That many-row grain is the calculation-snapshot grain. There is no unique key on `pr_id`, so a recalculation does not have to delete the previous row. `calculated_at` and a definition version are not columns yet. `time_to_first_review` and `time_to_merge` are integers whose historical unit was not stored. New writers treat those integers as minutes. `review_time_minutes` already names minutes. `review_metrics` does not yet reference `pr_review`.

DORA deployment frequency, lead time from deploy, change-failure rate, and incident links are not tables. The product description mentions them. The schema does not. They stay out of this CDM until an owner and a payload exist.

No service computes these integers yet. The columns are storage only.

## 14. Code component and dependency relationships

A component belongs to one repository. Dependencies are directed edges between components. Findings can optionally name one component. Changed-file paths and finding paths are strings, so a path match to `code_component.path` is not enforced.

## 15. Change intelligence and scope analysis

An analysis belongs to one pull request and has many findings. A finding may name one component. Expected scope and actual scope each belong to a pull request and are text. Scope findings belong only to an actual scope.

Task descriptions can supply context through the Team 2 API. They are not copied into `expected_change_scope`. The expected-scope text is Team 3 storage and is not a structured acceptance-criteria document.

## 16. Ingestion receipts and idempotency

Implemented uniqueness is `(organization_id, connection_id, delivery_id)`.

| Case | Implemented result |
|---|---|
| No receipt for that key | `record_delivery` inserts one row |
| Same key and same fingerprint | Outcome `duplicate`. The stored `receipt_id` is returned. No second row |
| Same key and a different fingerprint | Outcome `conflict`. The stored fingerprint and canonical row are left unchanged |
| Same `delivery_id` with a different organization or connection | A different key, so a separate receipt is allowed |

`record_delivery` is a model helper. It is not an HTTP API. Outcome labels `inserted`, `duplicate`, and `conflict` are helper results. They are not an approved CT-03 acknowledgement enum.

`last_applied_source_revision` on the six engineering entities, and `source_revision` on the receipt, store revision text. The model does not sort those values and does not drop a row because a SHA or timestamp looks older. Delete operations and patch text have no schema behavior: there is no `deleted_at` and no `patch` column.

The fingerprint column stores a string. The approved byte form of that fingerprint is not defined, because CT-03 v0.1 is still a draft.

## 17. Data lifecycle and historical data handling

| Topic | Implemented behavior |
|---|---|
| Insert identity | Application UUID primary keys |
| Provider time | Timezone-aware values. A value with no offset is rejected before insert on the provider timestamp columns |
| Bookkeeping time | Naive `timestamp`. Not a provider time |
| Revision | Text of the last applied revision. Previous revisions are not kept as rows |
| Changed file | One current row per pull request and path. Not a history per head SHA |
| Contributor after employee deactivation | The UUID remains. Team 3 does not store `employee.status` |
| Department or team change | No transfer table. A later update would replace the snapshot |
| Task history | Not stored |
| Delete | No tombstone. Foreign keys do not cascade. `eng001_0008` states `ON DELETE NO ACTION` |
| Receipt | Retained for its delivery key. A conflict does not overwrite it |
| Downgrade | `eng001_0005` refuses to restore a required `branch_id` when any commit has a null branch, and it does not delete that commit |

## 18. Indexes, uniqueness, and validation

Unique constraints:

| Name | Columns |
|---|---|
| `uq_repository_org_provider_external` | `organization_id`, `provider`, `provider_repository_id` |
| `uq_repository_org_full_name` | `organization_id`, `full_name` |
| `uq_commit_repository_sha` | `repository_id`, `sha` |
| `uq_pull_request_repository_provider_pr` | `repository_id`, `provider_pull_request_id` |
| `uq_pr_review_pr_provider_review` | `pr_id`, `provider_review_id` |
| `uq_commit_branch_commit_id_branch_id` | `commit_id`, `branch_id` |
| `uq_commit_pr_link_commit_id_pr_id` | `commit_id`, `pr_id` |
| `uq_ingestion_receipt_org_connection_delivery` | `organization_id`, `connection_id`, `delivery_id` |
| `uq_build_commit_build_id_commit_id` | `build_id`, `commit_id` |
| `uq_build_pull_request_build_id_pr_id` | `build_id`, `pr_id` |

Partial unique indexes, which ignore nulls:

| Name | Columns | Predicate |
|---|---|---|
| `uq_branch_repository_name` | `repository_id`, `name` | `name IS NOT NULL` |
| `uq_pr_changed_file_pr_id_file_path` | `pr_id`, `file_path` | `file_path IS NOT NULL` |
| `uq_contributor_identity_org_provider_user` | `organization_id`, `provider`, `provider_user_id` | `provider_user_id IS NOT NULL` |
| `uq_build_repository_provider_external` | `repository_id`, `provider`, `provider_build_id` | `provider_build_id IS NOT NULL` |
| `uq_deployment_repository_provider_external` | `repository_id`, `provider`, `provider_deployment_id` | `provider_deployment_id IS NOT NULL` |

`eng001_0008` also indexes `build.repository_id`, `build_commit.commit_id`, `build_pull_request.pr_id`, `deployment.repository_id`, `deployment.build_id`, and `deployment.commit_id`. `build_id` on the link tables is the first column of the pair unique constraint.

Check constraints, and only these, require a provider name when a vendor id is present:

- `ck_build_provider_id_requires_provider`
- `ck_deployment_provider_id_requires_provider`

`status` is not in either check. A writer may store any string of up to 50 characters, including values that do not match an example.

Secondary indexes from `eng001_0007` cover foreign keys that are not already the first column of a unique index: `commit.branch_id`, both commit contributor ids, `pull_request.author_contributor_identity_id`, `pr_review.reviewer_contributor_identity_id`, `commit_branch.branch_id`, `task_pr_link.pr_id`, `commit_pr_link.pr_id`, `code_component.repository_id`, both dependency foreign keys, `pr_metrics.pr_id`, `review_metrics.pr_id`, `change_analysis.pr_id`, `change_finding.analysis_id`, `change_finding.component_id`, both scope `pr_id` columns, and `scope_finding.actual_scope_id`.

Validation implemented in the application:

- `repository.organization_id`, contributor Team 1 ids, and receipt `organization_id` and `canonical_id` must be UUIDs or null where null is allowed.
- Provider timestamps must include an offset.
- PostgreSQL UUID columns reject non-UUID text at the database.
- `eng001_0003` aborts when an existing `organization_id` is not canonical UUID text. It does not rewrite the value.
- `eng001_0005` aborts when duplicate branch names, changed-file paths, or commit/PR pairs already exist. It does not delete them.

## 19. ER diagram

Solid relationships are Team 3 foreign keys. Team 1 and Team 2 boxes are external UUID references and are not foreign keys. `ingestion_receipt.canonical_id` is intentionally unconnected.

```mermaid
erDiagram
  team1_organization ||--o{ repository : "organization_id"
  team1_organization ||--o{ contributor_identity : "organization_id"
  team1_organization ||--o{ ingestion_receipt : "organization_id"
  team1_employee |o--o{ contributor_identity : "employee_id"
  team1_department |o--o{ contributor_identity : "department_id"
  team1_team |o--o{ contributor_identity : "team_id"
  team1_employee |o--o{ pull_request : "created_by"
  team1_employee |o--o{ pull_request : "merged_by"
  team1_employee |o--o{ pr_review : "reviewer_id"
  team1_employee |o--o{ review_metrics : "reviewer_id"
  team1_employee |o--o{ task_pr_link : "created_by"
  team2_task ||--o{ task_pr_link : "task_id"
  team2_project ||--o{ team2_task : "resolved by Team 2 API"

  repository ||--o{ branch : contains
  repository ||--o{ commit : contains
  repository ||--o{ pull_request : contains
  repository ||--o{ code_component : contains
  repository ||--o{ build : contains
  repository ||--o{ deployment : contains
  build ||--o{ build_commit : records
  commit ||--o{ build_commit : "built as"
  build ||--o{ build_pull_request : records
  pull_request ||--o{ build_pull_request : "built with"
  build |o--o{ deployment : "optional build_id"
  commit |o--o{ deployment : "optional commit_id"
  branch o|--o{ commit : "optional branch_id"
  commit ||--o{ commit_branch : membership
  branch ||--o{ commit_branch : membership
  commit ||--o{ commit_pr_link : linked
  pull_request ||--o{ commit_pr_link : linked
  pull_request ||--o{ pr_changed_file : files
  pull_request ||--o{ pr_review : reviews
  pull_request ||--o{ task_pr_link : correlates
  pull_request ||--o{ pr_metrics : measures
  pull_request ||--o{ review_metrics : measures
  pull_request ||--o{ change_analysis : analyzes
  pull_request ||--o{ expected_change_scope : expects
  pull_request ||--o{ actual_change_scope : observes
  change_analysis ||--o{ change_finding : finds
  code_component o|--o{ change_finding : "optional component"
  code_component ||--o{ component_dependency : depends
  code_component ||--o{ component_dependency : required_by
  actual_change_scope ||--o{ scope_finding : finds
  contributor_identity o|--o{ commit : authors
  contributor_identity o|--o{ commit : committers
  contributor_identity o|--o{ pull_request : authors
  contributor_identity o|--o{ pr_review : reviews
```

`team2_project` is shown only to record that the project is reached from the task. There is no Team 3 row for it.

## 20. Assumptions, limitations, and future extensions

### Implemented and aligned

- Twenty-four Team 3 tables, with provider strings separate from UUID primary keys.
- Canonical `build` and `deployment`, with many-to-many build links to commits and pull requests.
- Optional employee, department, and team UUIDs on `contributor_identity`.
- Many-to-many commits and branches through `commit_branch`.
- Task correlation through `task_id` only.
- Receipt idempotency on organization, connection, and delivery id.

### Mismatches between the schema and the surrounding intent

| Topic | Schema today | Intended reading |
|---|---|---|
| `project_id` | Not stored | Obtain it from Team 2 with `task_id`. Do not add a column unless a later decision says the API is insufficient |
| `parent_task_id` | Not stored | Remains a Team 2 field. Correlate the subtask's own `task_id` |
| `commit.branch_id` | Still present and nullable | Non-authoritative leftover. Membership is `commit_branch`. Consistency rules are in the design review |
| `analyzed_by` | `varchar(50)` | Stays an opaque producer label. Not an employee UUID |
| `pr_metrics` | Many rows per pull request. Two durations have no stored unit. No `calculated_at` | Snapshot grain is accepted. Uniqueness on `pr_id` is rejected. Calculation time and definition version are a later revision |
| Expected and actual scope | Both point at the pull request only | Comparison links are proposed, not implemented |
| Task link | `(task_id, pr_id)` is not unique | Repeat links are possible |
| Dependency | Pair is not unique | Repeat edges are possible |
| CT-03 draft ids | Examples are not UUIDs | The columns require UUIDs for organization ids |
| Live database | `neondb` was verified at `eng001_0002` | The CDM includes `eng001_0003` through `eng001_0008`, which are not applied until an upgrade is approved |
| Team 1 wording | Asks for foreign keys | Implemented as UUID values without a cross-database constraint |

### Dependent on another team

| Item | Depends on |
|---|---|
| Task description, notes, and activities | Team 2 API. Not copied into Team 3 |
| Structured acceptance criteria | Not assumed. Not stored |
| Full task event history | Not assumed. Not stored |
| CT-03 endpoint, authentication, acknowledgement enum, and fingerprint byte form | Draft only |
| Patch text | A future approved size, redaction, and retention rule |
| Delete or tombstone behavior | A future rule. Canonical rows are not removed by a schema feature today |
| Ordering of `source.revision` | Text is stored. Comparison is not defined |
| Team 5 build and deployment payload | Not defined. The tables exist. No import writes them |
| Deployment Frequency and Lead Time formulas | Named in the specification. Not calculated from `finished_at` |
| Incident, service, and RCA | Team 4. A future incident may cite `deployment_id`. Team 3 does not store it |

### Future Team 3 extensions, not in the schema

The design review specifies these. None are implemented.

- Remove `commit.branch_id` after readers use `commit_branch` only.
- Nullable `expected_change_scope.task_id` and nullable `actual_change_scope.expected_scope_id`, plus `calculated_at` on the actual scope.
- Nullable `calculated_at` and `definition_version` on both metrics tables, a non-unique `(pr_id, calculated_at)` index, and an optional `review_metrics.review_id`.
- A unique `(task_id, pr_id)` and a unique dependency pair, only if a later product rule requires them.
- A structured actor kind for service or AI producers, only after `analyzed_by` has a confirmed meaning. Do not retype that column to `employee_id` on the current evidence.
