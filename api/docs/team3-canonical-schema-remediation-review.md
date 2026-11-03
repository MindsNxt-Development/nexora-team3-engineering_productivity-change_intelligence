# Team 3 canonical schema remediation review

Date: 2026-10-30. Phase 1 is a review and a remediation plan. It does not change models, migrations, or `neondb`.

The working baseline is Alembic `eng001_0002` on Neon PostgreSQL 18.6, database `neondb`, schema `public`: 17 application tables, 18 including `alembic_version`, 20 foreign keys, and the five scoped unique constraints. Post-migration verification matched this database to the SQLAlchemy models.

CT-03 version 0.1 is still a draft. This plan uses that draft and the Team 1 organizational contract as the best available inputs. Each choice that can change when another team finalizes a contract is listed as an assumption in section F. Those assumptions are not approvals of the draft.

## A. Audit of the current schema

### What is implemented

| Area | Current state |
|---|---|
| Canonical keys | UUID primary keys generated in the application |
| Repository identity | `(organization_id, provider, provider_repository_id)` and `(organization_id, full_name)` |
| Commit identity | `(repository_id, sha)`, `parent_shas` JSON |
| Pull request identity | `(repository_id, provider_pull_request_id)` |
| Review identity | `(pr_id, provider_review_id)` |
| Provider users | Strings on commit, pull request, and review, separate from employee UUID columns |
| Organization | `repository.organization_id` `varchar(255)`, nullable, no foreign key |
| Employee slots | Nullable UUIDs on `created_by`, `merged_by`, `reviewer_id`. No employee UUID on `commit` |
| Task link | `task_pr_link.task_id` required UUID, no foreign key. The link row itself is optional |
| Timestamps | Provider event columns are `timestamptz`. Bookkeeping `created_at` and `updated_at` are `timestamp` without time zone |
| API and ingestion | Route, service, and team-client modules are empty |

### What the current 17 tables cannot do

| Gap | Evidence |
|---|---|
| Organization id is not a UUID | Team 1's `organization_id` is a UUID. The column is a nullable string. |
| No department or team reference | Team 1 has those UUIDs. Team 3 has no column for them. |
| No reusable contributor map | GitHub identity is repeated on each commit. `employee_id` can be absent, and there is no row that records an unmapped contributor. |
| Commit cannot be stored from the CT-03 commit example | `commit.branch_id` is `NOT NULL`. The draft commit record has no branch. |
| Branch and changed file are not idempotent | No unique `(repository_id, name)` or `(pr_id, file_path)`. Composite external ids are not columns. |
| Duplicate delivery cannot be acknowledged | No receipt, `delivery_id`, or fingerprint. |
| Stale revision cannot be stored | No `source.revision` column. SHA and timestamps are not an order. |
| Patch text cannot be stored | `patch_availability` exists. `patch` does not. |
| Envelope metadata cannot be stored | `connection_id`, `correlation_id`, `observed_at`, `sent_at`, and `operation` have no columns. |
| No secondary foreign-key indexes | The live catalog has 23 indexes, all primary-key or unique-constraint indexes. |

Ownership that stays:

- No organization, department, team, employee, user, or role table.
- No GitHub credential or webhook secret.
- No project or epic table. `references.project_id` is not written to `task_id`.
- `deployment_metrics` and `incident_pr_link` stay absent.

## B. Table-by-table gap analysis

| Table | Fits the six entities | Gap against available Team 1 and CT-03 inputs |
|---|---|---|
| `repository` | Provider id, name, URL, visibility, archived, disabled, provider times | `organization_id` is a nullable string, not a Team 1 UUID. No receipt link. |
| `branch` | Name, default, protected, head SHA, provider time | Not unique per repository. External id is not stored. Force-push has no stored revision. |
| `commit` | SHA, parents, message, author, committer, times, URL | `branch_id` required. No optional `employee_id`. No contributor row. |
| `pull_request` | Provider PR id, number, branches, SHAs, state, draft, provider times | `created_by` and `merged_by` are unnamed relative to `employee_id`. No revision. `number` is not a unique key. |
| `pr_changed_file` | Path, previous path, status, counts, availability | Not unique per pull request. No snapshot key. No patch text. |
| `pr_review` | Provider review id, state, body, commit SHA, submitted time | `reviewer_id` is not defined as `employee_id`. No revision. |
| `task_pr_link` | Optional task correlation | `task_id` type is an unverified assumption that Team 2 uses UUID. No `project_id`. |
| `commit_pr_link` | Commit-to-PR link | No unique `(commit_id, pr_id)`. |
| `code_component` | Component catalog | Path not unique per repository. Not required for CT-03 ingestion. |
| `component_dependency` | Dependency edge | Pair not unique. No same-repository check. |
| `pr_metrics` | Stored integers | Units unnamed except `review_time_minutes`. Not unique per pull request. |
| `review_metrics` | Reviewer UUID and minutes | Not tied to `pr_review`. |
| `change_analysis` | Analysis header | `analyzed_by` is `varchar(50)`, not an employee UUID. |
| `change_finding` | Finding text and optional component | File path is not a foreign key to `pr_changed_file`. |
| `expected_change_scope` | Text scope | Not linked to a task or to actual scope. |
| `actual_change_scope` | Text scope and percentage | No `expected_scope_id`. |
| `scope_finding` | Finding on an actual scope | No expected-scope or changed-file foreign key. |

CT-03 payload mismatches that are factual, not approved wire rules:

| Payload field | Model |
|---|---|
| `repository.html_url` | `repository.url` |
| Branch `head_sha` | `branch.last_commit_sha` |
| Pull request `body` | `description` |
| Pull request `created_at`, `updated_at` | `provider_created_at`, `provider_updated_at` |
| Changed file `path` | `file_path` |
| Review `body` | `comments` |
| `author_external_id`, `reviewer_external_id` | String columns, not `created_by` or `reviewer_id` |
| Branch and file `source.external_id` | Not stored |
| `patch` | Not stored |
| Envelope fields in section H of the ingestion design | Not stored |
| Example `references.repository_id` such as `repository-example-01` | Not a UUID primary key |

## C. Proposed target canonical model

The target keeps the 17 tables and their UUID primary keys. Provider identifiers stay strings. Team 1 references are UUIDs with no database foreign key into Team 1. New tables are limited to contributor mapping and ingestion receipts.

### Repository

`repository.organization_id` becomes `uuid`, nullable until a precheck shows it can be required. It stores Team 1 `organization.organization_id`. `provider` and `provider_repository_id` stay strings. The two existing unique constraints stay, with `organization_id` as UUID.

### Contributor map

New table `contributor_identity`:

| Column | Type | Role |
|---|---|---|
| `contributor_identity_id` | UUID primary key | Team 3 id |
| `organization_id` | UUID, required | Team 1 organization |
| `employee_id` | UUID, nullable | Team 1 employee. Null means an unmapped GitHub contributor |
| `department_id` | UUID, nullable | Optional snapshot. Not a department master |
| `team_id` | UUID, nullable | Optional snapshot. Not a team master |
| `provider` | string | `github` for this flow |
| `provider_user_id` | string, nullable | GitHub user id |
| `github_login` | string, nullable | Login, because Team 1 does not store it |
| `display_name` | string, nullable | |
| `email` | string, nullable | |
| `created_at`, `updated_at` | naive timestamps | Same bookkeeping style as the other tables |

Unique `(organization_id, provider, provider_user_id)` where `provider_user_id` is not null. A second unique key on `(organization_id, provider, email)` is deferred until duplicate-email behavior is seen in real deliveries. `user_id` is not stored. Inactive employees remain valid because the UUID is not deleted and Team 3 does not store `employee.status`.

`commit` gains nullable `author_contributor_identity_id` and `committer_contributor_identity_id`. `pull_request` gains nullable `author_contributor_identity_id`. `pr_review` gains nullable `reviewer_contributor_identity_id`. Existing `created_by`, `merged_by`, and `reviewer_id` stay, and writers set them only from `contributor_identity.employee_id` when that UUID is present.

### Branch, commit, changed file

| Change | Target |
|---|---|
| Branch | Unique `(repository_id, name)` for non-null names. Upsert key is repository plus exact name. The composite external id is not parsed. |
| Commit | `branch_id` becomes nullable. Identity remains `(repository_id, sha)`. A commit from the draft payload is stored without inventing a branch. |
| Changed file | Unique `(pr_id, file_path)` for non-null paths. One current row per path. `previous_path` and `patch_availability` stay. `patch` is not added. |

`last_applied_source_revision` is a nullable string on `repository`, `branch`, `commit`, `pull_request`, `pr_changed_file`, and `pr_review`. It records the last `source.revision` text that was applied. It is not sorted as a timestamp or as a SHA.

### Receipt

New table `ingestion_receipt`:

| Column | Type | Role |
|---|---|---|
| `receipt_id` | UUID primary key | Returned to the caller |
| `organization_id` | UUID, required | Same Team 1 organization |
| `connection_id` | string, required | Team 5 connection reference, opaque |
| `delivery_id` | string, required | Stable across retry |
| `fingerprint` | string, required | Hash of the canonical payload bytes once the byte form is fixed in code |
| `entity_type` | string, required | One of the six entity names |
| `operation` | string, required | Stored as sent |
| `status` | string, required | See the working rules below |
| `canonical_id` | UUID, nullable | The Team 3 primary key when a row was written or matched |
| `correlation_id` | string, nullable | |
| `source_revision` | string, nullable | Copied from the payload. Not an order key |
| `observed_at`, `sent_at` | `timestamptz`, nullable | Envelope times. Not bookkeeping times |
| `created_at` | naive timestamp | When Team 3 stored the receipt |

Unique `(organization_id, connection_id, delivery_id)`.

Working ingestion rules, revisable under section F:

| Case | Result |
|---|---|
| Same delivery id and same fingerprint | `duplicate`. Return the original receipt and canonical id. No second row. |
| Same delivery id and a different fingerprint | `conflict`. Leave the canonical row unchanged. |
| New delivery for an existing provider identity | Update mapped columns and `last_applied_source_revision`. Do not drop the row because a SHA or timestamp looks older. |
| `operation` `delete` | `rejected` on the receipt. Canonical rows stay. |
| Non-null `patch` | `rejected`. Availability-only rows can still be upserted when the rest of the file is valid. |
| Missing parent | `parent_not_ready` on the receipt. No child insert. |
| `commit` with no resolvable branch | Insert with `branch_id` null. |
| `references.project_id` | Accepted on the payload and not stored. |
| `task_id` | Written only when a caller supplies a UUID to `task_pr_link`. GitHub ingestion does not require it. |

`project_id` is not a new column. `task_pr_link` stays the optional task association.

### Validation that stays in the application

Draft enum strings are stored as strings. Database `CHECK` constraints for `visibility`, pull-request `state`, file `status`, review `state`, and `patch_availability` wait until a payload outside those lists is a confirmed requirement. The application rejects a date-time that has no offset before writing a `timestamptz` column. Values that exceed the existing `varchar` widths are rejected rather than truncated.

### Indexes

Add non-unique btree indexes on the foreign keys that are not already the leading column of a unique index, including the new contributor and receipt foreign keys. Unique constraints listed above create their own indexes.

## D. Prioritized remediation

| Order | Change | New table or column | Priority |
|---|---|---|---|
| 1 | `repository.organization_id` to UUID | Column type change | Critical |
| 2 | `contributor_identity` and nullable contributor foreign keys | New table and nullable columns | Critical |
| 3 | `commit.branch_id` nullable | Nullability only | Critical |
| 4 | Unique branch name and unique changed-file path | Constraints | Critical |
| 5 | `last_applied_source_revision` on the six entities | Nullable columns | High |
| 6 | `ingestion_receipt` | New table | Critical |
| 7 | Foreign-key indexes | Indexes only | Medium |
| 8 | Optional `department_id` and `team_id` on `contributor_identity` | Nullable columns on the new table | Medium |
| 9 | Unique `(commit_id, pr_id)` and a decision on `pr_metrics` grain | Constraints | Medium |
| 10 | `analyzed_by` left as `varchar(50)` | None in this phase | Low |

Patch text, tombstones, `project_id`, deployment tables, and `NOT NULL` on every draft-required field are not in this phase.

## E. Migration sequence

All revisions follow `eng001_0002`. Apply them only with `alembic upgrade`. Do not stamp. Do not downgrade `neondb` after rows exist. Before each revision, precheck the predicates below. This plan does not run those queries.

| Revision | Depends on | Upgrade | Precheck | Rollback |
|---|---|---|---|---|
| `eng001_0003` | `eng001_0002` | Alter `repository.organization_id` from `varchar(255)` to `uuid`, using a cast that accepts only canonical UUID text | Zero rows where `organization_id` is not null and is not a UUID | Restoring `varchar` is possible while the column is empty or every value is a UUID. Downgrade after non-UUID writes is impossible. |
| `eng001_0004` | `eng001_0003` | Create `contributor_identity`. Add nullable contributor foreign keys on commit, pull request, and review | None if the table is new | Drop the foreign keys and the table. Existing GitHub string columns remain. |
| `eng001_0005` | `eng001_0002` can run beside 0004, after 0002 | Make `commit.branch_id` nullable. Add partial unique indexes on `(repository_id, name)` and `(pr_id, file_path)` | Zero duplicate non-null branch names per repository. Zero duplicate non-null paths per pull request | Restoring `branch_id` `NOT NULL` fails if any commit has a null branch. Dropping the unique indexes does not delete rows. |
| `eng001_0006` | `eng001_0003` | Add `last_applied_source_revision` on the six entities. Create `ingestion_receipt` | None | Drop the columns and the receipt table. Canonical rows remain. |
| `eng001_0007` | `eng001_0004` and `eng001_0006` | Create the secondary foreign-key indexes | None | Drop the indexes. |

`eng001_0005` does not depend on the UUID conversion. `eng001_0006` uses `organization_id` UUID on the receipt, so it follows `eng001_0003`.

Risks:

- A failed `organization_id` cast aborts `eng001_0003` and leaves the database at `eng001_0002` if the migration runs in one transaction.
- Partial unique indexes are valid on PostgreSQL 18. They do not deduplicate null names or null paths.
- Nullable `branch_id` changes the ERD's required relationship. Existing commits that have a branch stay valid.
- Receipt uniqueness does not protect a second request that uses a new `delivery_id` for the same GitHub object. Entity unique keys do that.
- Downgrade of `eng001_0002` is already destructive and is not part of this sequence.

## F. Assumptions that can be revised

| ID | Working assumption | Revises when |
|---|---|---|
| F-01 | The stored organization id is Team 1's UUID, exchanged on the wire as a UUID string. | Team 1 or Team 5 publish a different identifier. |
| F-02 | `created_by`, `merged_by`, and `reviewer_id` store `employee_id`, never `user_id`. | Team 1 assigns those columns to the login id. |
| F-03 | Unmapped contributors are `contributor_identity` rows with `employee_id` null. Historical UUIDs stay after the employee becomes inactive. | Team 1 requires a different mapping record. |
| F-04 | `department_id` and `team_id` are optional snapshots, not current-master lookups and not a second HRMS. | Team 3 chooses read-time lookup only. |
| F-05 | `github_login` is stored on `contributor_identity` because Team 1's employee table has no GitHub handle. | Team 1 adds that column and asks Team 3 to stop storing it. |
| F-06 | Branch identity is `(repository_id, name)`. The draft `owner:ref` string is not parsed. | Team 5 publishes a branch id that is not the name. |
| F-07 | A commit may exist with `branch_id` null. SHA uniqueness stays per repository. | A later contract requires a branch on every commit. |
| F-08 | A changed file is one current row per `(pr_id, file_path)`, not a snapshot per head SHA. | Team 5 requires file history per commit. |
| F-09 | `patch` text is refused. `patch_availability` is stored. | A size, redaction, classification, and retention rule is published. |
| F-10 | `source.revision` is stored and is not used as a sort key. A different delivery updates the row. The same delivery id with a different fingerprint conflicts. | A signed comparison function says otherwise. |
| F-11 | `delete` does not remove canonical rows. | A delete or tombstone rule is published. |
| F-12 | Idempotency scope is organization, connection, and delivery id. The fingerprint is a hash of a canonical JSON form chosen in the later ingestion code. | The wire contract defines a different scope or byte form. |
| F-13 | `task_id` remains an optional UUID. `project_id` is not stored. | Team 2 publishes the real identifiers. |
| F-14 | Draft enum lists are application checks, not database checks. | The value sets are closed. |
| F-15 | The ingestion route is not chosen here. The receipt table does not imply `POST /internal/v1/engineering/import`. | The transport decision is published. |

## G. Tests required before the revisions are applied

Existing unit tests for the 17 tables, scoped uniques, and CT-03 mapping stay. New tests are written with the migration, not before this plan is approved.

| Test | Proves |
|---|---|
| Upgrade `eng001_0002` through `eng001_0007` on an empty database, then downgrade only that empty database | The chain applies and reverses when no rows violate the rollback limits |
| `organization_id` accepts a UUID and rejects a non-UUID | F-01 |
| Two organizations can store the same `provider_repository_id` | Tenant scope remains |
| A `contributor_identity` row with null `employee_id` is valid, and a second row with the same provider user id in that organization is not | F-03 |
| `created_by` is not written from `author_external_id` | Provider ids stay separate from employee UUIDs |
| A commit insert with null `branch_id` succeeds, and `(repository_id, sha)` still rejects a duplicate SHA | F-07 |
| Two branches with the same name in one repository are rejected. The same name in two repositories is allowed | F-06 |
| Two changed files with the same path on one pull request are rejected | F-08 |
| Replaying one receipt returns the same `receipt_id` and does not insert a second canonical row | F-12 |
| The same `delivery_id` with a different fingerprint leaves the canonical row unchanged | F-10 |
| A payload with non-null `patch` creates no `pr_changed_file` row | F-09 |
| A `delete` operation creates no tombstone and removes no canonical row | F-11 |
| `references.project_id` creates no `task_pr_link` | F-13 |
| A date-time without an offset is rejected before insert | Application validation |
| Provider timestamps remain `timestamptz` and bookkeeping timestamps remain naive | No regression of `eng001_0002` |
| The 17 original tables and 20 original foreign keys still exist after the new revisions | Backward compatibility |

## Next implementation step

After this review is approved, implement `eng001_0003` through `eng001_0007` in that order, with the prechecks in section E, and add the tests in section G. Do not open an ingestion route in that step.

## Implementation note

The revisions are implemented and have not been applied to `neondb`. Two adjustments are recorded in `api/docs/eng-001-erd-deviations.md` and `api/docs/eng001-phase1-migration-preflight.md`:

- Alembic uses one linear head, so `eng001_0005` follows `eng001_0004` and `eng001_0006` follows `eng001_0005`.
- `commit_branch` records many branches for one commit. `commit.branch_id` is still the nullable pointer from this plan, and it is not unique.
