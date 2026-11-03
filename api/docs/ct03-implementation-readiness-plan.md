# CT-03 implementation readiness plan

Date: 2026-10-30. Planning only. No model, migration, API, or database change is authorized by this document.

CT-03 version 0.1 remains a draft. The GitHub handoff requirement is approved. The wire contract is not. The decision register is `api/docs/ct03-decision-register.md`. Schema changes are listed in `api/docs/ct03-schema-remediation-plan.md`.

## Verified baseline

Neon PostgreSQL 18.6, database `neondb`, schema `public`, Alembic revision `eng001_0002`.

| Check | Result |
|---|---|
| Application tables | 17, matching the SQLAlchemy models |
| Tables including `alembic_version` | 18 |
| Foreign keys | 20, `NO ACTION` |
| Scoped unique constraints | The five keys from `eng001_0002` |
| Live database versus models | Match, per `api/docs/post-migration-database-verification.md` |
| HTTP API, services, and team clients | Empty modules. No ingestion route. |
| CT-03 fixtures and mapping tests | Present. Contract status in the fixtures is `draft`. 7 mapping tests stay skipped for unresolved decisions. |

`eng001_0001` and `eng001_0002` are applied. Further schema work needs a new revision. Those two files stay unchanged.

Team 3 owns the canonical engineering rows. Team 5 owns GitHub credentials, webhooks, retrieval, sync, and delivery infrastructure. Team 1 owns organization and employee master data. Team 2 owns projects and tasks. This plan does not copy those masters into Team 3.

## Readiness

Team 3 can store the six CT-03 record types only up to the columns that already exist. It cannot safely accept a Team 5 delivery.

Blocking gaps:

- No approved route, workload proof, or error matrix (D01, D02, D08).
- `repository.organization_id` is a nullable `varchar(255)`. Team 1's contract uses an immutable UUID. The CT-03 draft calls the same field an opaque string. Those contracts are not reconciled.
- Branch external ids and changed-file external ids are not stored, and neither identity is unique.
- `commit.branch_id` is required. The CT-03 commit record has no branch.
- `source.revision`, `delivery_id`, and `receipt_id` have no table, so duplicate, stale, and retry behavior cannot be durable.
- Non-null patch text has no column. Dropping it and returning `applied` would lose content.
- API modules that would host ingestion are empty.

## A. Organization identifiers

| | |
|---|---|
| Team 1 | `organization.organization_id` is an immutable UUID. Business codes are display values. |
| Team 3 today | `repository.organization_id` is `varchar(255)`, nullable, with no foreign key. It is part of both repository unique keys. Child rows reach it through `repository_id`. |
| CT-03 draft | `organization_id` is a required opaque string. The body field does not prove tenancy. |

The column can hold a UUID rendered as text, and it can hold other strings. It can also be null, and PostgreSQL unique constraints do not collapse nulls. A verified live database does not remove that gap.

Required decision: one written rule for the stored form, shared by Team 1, Team 5, and the coordinator. This plan does not choose UUID versus opaque string. A database foreign key into Team 1 is out of scope because CT-03 prohibits cross-team database access.

## B. Employee and committer identity

Current columns:

| Column | Type | Meaning today |
|---|---|---|
| `commit.author_name`, `author_email`, `author_provider_user_id` | strings | GitHub commit author. No employee UUID on `commit`. |
| `commit.committer_*` | strings | GitHub committer. |
| `pull_request.author_external_id` | string | GitHub user id. |
| `pull_request.created_by`, `merged_by` | nullable UUID, no foreign key | ERD employee slots. CT-03 does not fill them. |
| `pr_review.reviewer_external_id` | string | GitHub reviewer. |
| `pr_review.reviewer_id`, `review_metrics.reviewer_id` | nullable UUID, no foreign key | ERD employee slots. |

`employee_id` and `user.user_id` are different Team 1 identifiers. The Team 3 columns are not named `employee_id`. Nothing in the schema says which Team 1 id they store.

Unmapped GitHub authors can remain stored because the employee UUID columns are nullable and the provider strings are separate. There is no row that records "considered and left unmapped." Team 1's recommended `committer_identity` table does not exist. Adding it is a new table and waits for Team 1 confirmation of `employee_id` versus `user_id`, the match rule, and whether the GitHub login lives in Team 3. Team 1 does not store GitHub handles on `employee`.

Inactive employees stay valid historical references in Team 1 because departure is a status update, not a delete. Team 3 stores no employee status, so it will not reject a stored UUID when Team 1 marks the employee inactive. That behavior is latent until a mapping writer exists.

Team 1 has no department or team transfer history. Team 3 has no `department_id` or `team_id`. Current-assignment lookup and a point-in-time UUID snapshot are different products. This plan does not add either until Team 1 and Team 3 choose one. Department and team master tables stay in Team 1.

## C. Repository identity

Implemented and verified:

- Canonical id: `repository.repository_id` UUID.
- Provider id: `provider_repository_id`.
- Scoped uniqueness: `(organization_id, provider, provider_repository_id)` and `(organization_id, full_name)`.
- `html_url` is stored in `url`.

Unresolved under D03: whether the UUID string is the canonical id Team 5 must store, and whether `organization_id` plus `provider` plus provider repository id is the approved external match key. The draft examples use non-UUID reference strings such as `repository-example-01`. Those values cannot be written into `repository_id`.

Two organizations can share one GitHub repository id once `organization_id` and `provider` are non-null. Null organization ids are not deduplicated.

## D. Branch identity

`branch` stores `repository_id`, `name`, `is_default`, `last_commit_sha`, `protected`, and `provider_updated_at`. There is no unique constraint on `(repository_id, name)` and no column for the draft external id `101001:refs/heads/main`.

Rename, recreation, head updates, and force-push are CT03-D05. The draft says a branch name is unique within a repository. The table does not enforce that. A retry can insert a second row. `last_commit_sha` is a string, not a foreign key to `commit`. Updating it for a force-push has no approved rule and no stored revision to compare.

## E. Commit identity

`uq_commit_repository_sha` is `(repository_id, sha)`. `parent_shas` is JSON. An empty list is the root-commit shape. Parent SHAs are not foreign keys.

`commit.branch_id` is a required foreign key. The CT-03 commit payload has no branch. Inserting a commit from that payload requires inventing a branch. This plan leaves `branch_id` required until D05 chooses one of these outcomes: Team 5 adds an approved branch reference, or Team 3 makes `branch_id` nullable. Neither change is made here.

SHA equality is identity inside a repository. It is not evidence of chronological order.

## F. Pull requests and reviews

Implemented match keys:

- Pull request: `(repository_id, provider_pull_request_id)`.
- Review: `(pr_id, provider_review_id)`.

`number` is not unique. `source_branch` and `target_branch` are strings. Review `commit_sha` is a string. Provider `created_at` and `updated_at` map to `provider_created_at` and `provider_updated_at`, not to naive bookkeeping timestamps.

A later delivery can overwrite those columns. Nothing stores `source.revision`, so the database cannot tell a stale update from a newer one. Arrival order is not an approved order. Duplicate detection needs the receipt decision, not these unique keys alone. The unique keys reject a second non-null provider id. They do not detect a changed body under the same delivery id.

## G. Changed files and patches

`pr_changed_file` stores `file_path`, `previous_path`, `status`, line counts, and `patch_availability`. There is no unique `(pr_id, file_path)`, no head SHA, and no `source.revision`. The draft external id `2042001:path` is not a column. A path can contain a colon, so splitting that example is not a parser.

`patch_availability` can be stored. `patch` text cannot. CT03-D06 must set the maximum size, redaction, classification, and retention before any patch column or receipt of non-null patch text. Team 5 must accept the rule it enforces before send. Until then, a changed-file delivery that includes patch text cannot be acknowledged as fully stored.

`truncated`, `binary`, and `not_available` stay explicit availability values. They are not an empty patch.

## H. Envelope, delivery, and receipt

| Field | Belongs in the 17 canonical tables today | Belongs in future ingestion infrastructure |
|---|---|---|
| `organization_id` | On `repository` only, after the type decision | Proven from workload identity, not from the body alone |
| `source.provider` | On `repository.provider` | — |
| Record fields listed in the field-mapping document | Yes, where a column exists | — |
| `schema_version`, `connection_id`, `delivery_id`, `correlation_id`, `entity_type`, `operation` | No | Receipt or delivery log |
| `source.account_id`, `source.external_id` when it is not already the provider id or SHA, `source.parent_external_id`, `source.revision` | No, except the provider id or SHA already mapped | Receipt, plus a canonical revision only if D03 and D05 approve a column |
| `references.project_id` | No. It is not `task_pr_link.task_id` | Optional envelope value until Team 2 defines project ids |
| `references.repository_id`, `references.pull_request_id` | Only when they are the existing UUID primary keys | Team 5's copy of the canonical id |
| `observed_at`, `sent_at` | No. They are not `created_at` | Receipt |
| Idempotency key, fingerprint, `applied`, `duplicate`, `ignored_stale`, `rejected`, `quarantined` | No | Receipt store owned as ingestion infrastructure, not as a copy of GitHub sync state |

Team 5 keeps delivery checkpoints and GitHub retry state. Team 3 needs a durable receipt only so an acknowledgment can be repeated after a crash. That store is not one of the 17 entity tables. Its shape waits on the receipt decision.

## I. Revision and ordering

`source.revision` is a required draft string. The examples use SHAs, timestamps, and labels that do not share one sort. A commit SHA identifies content. It does not order pull-request updates. Provider timestamps are not an approved total order.

The sample acknowledgment revision `pr-revision-08` is not the same string as the sample request revision. Whether Team 3 echoes `source.revision` or assigns its own revision is D03 and is open.

Parent-first sending is a Team 5 behavior. Team 3 still needs a missing-parent outcome. The draft name is `PARENT_NOT_READY`. The HTTP status is D08. Delete and force-push are D05. No tombstone column exists.

## Team 2 boundary

Team 2 supplies project-management data. It does not own GitHub or pull-request ingestion.

`task_pr_link.task_id` is a required UUID and not a foreign key. `link_type` is a nullable string. No project, epic, description, intent, acceptance criteria, status, or assignee column exists. `team2_client.py` is empty. CT-03 `references.project_id` is not stored.

Minimum future needs, without inventing Team 2 names or paths:

| Need | Team 3 today | Requires Team 2 |
|---|---|---|
| Correlate a pull request to a task | `task_id` UUID column exists | Confirmation that this UUID is their immutable task id, and the allowed `link_type` values |
| Read intent for expected scope | Free-text `expected_change_scope.description` only | A published task, intent, and acceptance-criteria contract |
| Project correlation | Not stored | A published project id, distinct from `task_id` |
| Status and assignment | Not stored | A published contract if Team 3 is allowed to read them |

Team 3 can keep `task_pr_link` as an external UUID reference. It cannot fill intent or acceptance criteria from an assumed schema.

What Team 3 can implement later without Team 2: repository, branch, commit, pull request, changed file, review, and metrics that use only those rows. Expected-scope text can be entered inside Team 3, and it is not a substitute for Team 2 intent.

## Implementation sequence

| Phase | Work | Starts when |
|---|---|---|
| 1 | Close the decision register: organization id form, D01, D02, D03, D05, D06, D08, and durable receipt | Now. No schema change. |
| 2 | Schema remediation that the closed decisions require, as new Alembic revisions after `eng001_0002` | The relevant decision is approved. Foreign-key indexes are the only item that does not wait on another team. |
| 3 | Receipt store and ingestion endpoint on the approved route, with workload checks from D02 | D01, D02, D08, and the receipt decision |
| 4 | Validate and upsert the six entities using the approved identities. Refuse delete, stale overwrite, and non-null patch until those decisions exist | D03 and D05 for branch, commit, and changed file |
| 5 | Employee mapping for authors and reviewers | Team 1 match rule. After commits and reviews can be stored. |
| 6 | Metric calculations from timestamps already on the tables | Ingestion of pull requests and reviews. Team 3 defines the integer units. |
| 7 | Component, dependency, and change-intelligence writers | Changed-file identity is stable |
| 8 | Task correlation and expected scope from Team 2 | Team 2 contract. Can follow phase 4 for the link column that already exists, and must follow Team 2 for intent. |
| 9 | Contract tests from the CT-03 acceptance list, including two tenants and the skipped mapping cases | The decision each test names |

Phase 6 does not need phase 5 to compute cycle time from provider timestamps. Phase 5 is required before those metrics are attributed to a person. Phase 8 does not block GitHub ingestion. Phase 7 does not block phase 4.

D04, D07, D09, and D10 stay outside the first ingestion slice. D04 blocks Team 5's live GitHub calls, not a fixture-driven Team 3 test. D09 blocks DORA. D10 blocks read APIs for other teams.

## Next action

Send `api/docs/ct03-decision-register.md` to Team 1, Team 5 (Sagar), and the coordinator (Vignesh) for the open rows. Team 3 (Srushti) owns the canonical-semantics rows and does not implement them until the named confirmation is written into a CT-03 revision.

Do not apply a new migration, open an ingestion route, or add a receipt table before that confirmation.
