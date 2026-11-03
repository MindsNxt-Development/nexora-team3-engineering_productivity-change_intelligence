# Team 3 canonical data model design review

Date: 2026-11-02. Architecture review of the implemented model in `api/docs/team3-canonical-data-model.md`. No models, migrations, or database objects were changed.

Current implementation means the SQLAlchemy schema through `eng001_0007`. Proposed means a later revision. The live database has not been upgraded past `eng001_0002`.

## 1. Commit and branch relationship

### Finding

A commit is an object in a repository, identified by `(repository_id, sha)`. Git can reach that object from many branches. The schema already has two links:

| Link | What it can express |
|---|---|
| `commit_branch` | Many commits on one branch, and many branches for one commit. Unique `(commit_id, branch_id)`. Neither column is unique alone |
| `commit.branch_id` | At most one branch. Nullable. Not unique |

`commit.branch_id` was kept from the ERD when `commit_branch` was added so a commit could be stored without inventing a branch. It does not name a role that `commit_branch` lacks. It is not "the branch that first contained the commit," not a primary branch, and not the branch from a CT-03 commit delivery. The draft commit record has no branch. Branch head is `branch.last_commit_sha`, which is a SHA string and not a foreign key.

Both can be populated and disagree. `commit.branch_id` can also point at a branch in a different repository. No rule ties them together.

### Decision

`commit_branch` is the only authoritative membership. A commit belongs to zero, one, or many branches. `commit.branch_id` has no distinct purpose. It stays in the current schema as a non-authoritative leftover. New writers must not treat it as the membership list.

Until it is removed, these consistency rules apply:

- If `commit.branch_id` is set, a `commit_branch` row for that same commit and branch must exist.
- That branch's `repository_id` must equal the commit's `repository_id`.
- Additional `commit_branch` rows are valid. They are not required to match `branch_id`.
- A null `branch_id` with any number of membership rows is valid.
- Readers that need "which branches contain this commit" use `commit_branch` only.

### Proposed later change

Stop writing `commit.branch_id`. After no reader depends on it, drop the column and `ix_commit_branch_id` in a new revision. Do not replace it with a single required branch.

## 2. Contributor and actor identity

### Finding

The schema mixes three stored shapes and does not model a fourth.

| Kind | Implemented columns | Meaning that is supported |
|---|---|---|
| Human employee | `contributor_identity.employee_id`; `pull_request.created_by`; `pull_request.merged_by`; `pr_review.reviewer_id`; `review_metrics.reviewer_id`; `task_pr_link.created_by` | Team 1 `employee_id` UUID. Optional. Not a foreign key. `user_id` is absent |
| External GitHub identity | `contributor_identity.provider_user_id` and `github_login`; `commit.author_provider_user_id`; `commit.committer_provider_user_id`; `pull_request.author_external_id`; `pr_review.reviewer_external_id` | Provider strings. Separate from employee UUIDs |
| System or service identity | `change_analysis.analyzed_by` `varchar(50)` | Opaque label. The ERD types it as a string and does not mark it as an employee foreign key. The value set is not defined |
| AI agent identity | None | Not implemented |

`contributor_identity` is the map between a GitHub user and an optional employee. A null `employee_id` is an unmapped human or bot on GitHub. The table does not say which. `analyzed_by` is not that map. A 50-character string can hold a short name. It is not evidence that the value is an employee UUID. Converting it to `employee_id` would assign a meaning the column does not have.

Employee UUID columns also have no actor kind. They cannot say "this review was submitted by a service account that has an employee record" versus "this review was submitted by a person." That distinction is not required to keep the current columns.

### Decision

Leave `analyzed_by` as an opaque producer label. Do not rename it, retype it, or copy it into `employee_id`.

Human employee references stay UUID `employee_id` values. GitHub identities stay strings and optional `contributor_identity` rows. Service and AI producers are not new tables in this review. If a later analysis record must name a person, a service, or an agent, add an explicit actor kind at that time. Do not overload `analyzed_by` or `employee_id` to carry that kind.

## 3. Expected and actual change scope

### Finding

Comparison needs an expectation Team 3 owns and an observation Team 3 derives from the pull request and its changed files. Task context is an input, and the task link is optional.

| Table | Implemented relationship |
|---|---|
| `task_pr_link` | Optional. `task_id` UUID plus `pr_id`. Does not store task text |
| `expected_change_scope` | Many per pull request. Text `components`, `files`, and `description`. No `task_id` |
| `actual_change_scope` | Many per pull request. Text plus `expansion_percentage`. No link to an expected scope |
| `scope_finding` | Many per actual scope. `file_path` is a string |
| `pr_changed_file` | The file evidence. Not a foreign key from scope tables |

Nothing pairs one expectation with one observation. Nothing checks that an expected scope's `task_id` is one of the pull request's task links, because `task_id` is not on the scope row. Team 2 does not provide structured acceptance criteria. Descriptions and notes stay in Team 2 and are read when an analyst or a later job builds the expected-scope text.

### Decision

Team 3 owns both scope rows. The pull request is the required parent, because the actual change is observed on the pull request. `task_id` is an optional citation, not a copy of the task.

Proposed identifiers, not in the schema yet:

| Change | Rule |
|---|---|
| `expected_change_scope.task_id` | Nullable UUID. No foreign key. Null when no task was used. When set, it must equal a `task_pr_link.task_id` for the same `pr_id` |
| `actual_change_scope.expected_scope_id` | Nullable foreign key to `expected_change_scope`. Null when an observation has no expectation to compare |
| `actual_change_scope.calculated_at` | Timezone-aware time of that observation |
| `scope_finding` | Stays a child of the actual scope |

Cardinality: one pull request has many expected scopes and many actual scopes. One expected scope has many actual snapshots. One actual scope has many findings. Task correlation remains optional, so an expected scope with a null `task_id` is valid.

Do not store Team 2 description, notes, activities, or acceptance criteria as their own tables. `expected_change_scope.description` remains Team 3's derived text. `pr_changed_file` remains the file evidence. Scope text does not replace those rows.

## 4. Engineering metric record grain

### Finding

`pr_metrics` and `review_metrics` both allow many rows per pull request. Neither has a calculation time, a definition version, or a unique key on `pr_id`. `review_metrics` is not tied to `pr_review.review_id`. `time_to_first_review` and `time_to_merge` are integers with no unit. `review_time_minutes` names minutes. `created_at` is a nullable bookkeeping timestamp, not a calculation time.

A unique `pr_id` would keep one current row and destroy the previous calculation. Recalculation and historical reporting both need the previous row.

### Decision

The grain is an append-only calculation snapshot. Many `pr_metrics` rows per pull request, and many `review_metrics` rows per pull request, stay valid. Do not add a unique constraint on `pr_id`.

Proposed columns for a later revision:

| Column | Table | Rule |
|---|---|---|
| `calculated_at` | both | `timestamptz`. When the snapshot was calculated. Nullable on existing rows so the alter does not invent times |
| `definition_version` | both | String naming the calculation definition. Nullable until a writer supplies it |
| Duration columns | `pr_metrics` | Keep the integer columns. Document the unit as minutes for new writers. Do not rewrite existing integers, because their unit was never stored |

`review_metrics.reviewer_id` stays an optional employee UUID. A nullable `review_id` foreign key to `pr_review` is proposed so a snapshot can name the review it measured. It stays nullable because a pull-request-level review metric may not be one review.

Index `(pr_id, calculated_at)` on each metrics table for "latest snapshot" reads. That index is not unique.

Current rows remain valid snapshots with unknown calculation time and unknown definition. Readers must not treat a null `calculated_at` as "current."

## 5. Project and task references

### Finding

`task_pr_link` stores required `task_id` and does not store `project_id`. Team 2's response says every task belongs to one project and that project information is available from Team 2 APIs. Team 3 does not have a project table.

A stored `project_id` would repeat Team 2. The response does not say the task's project is immutable, so a copied value can become stale. The link still works when Team 2 is briefly unavailable: `task_id` is enough to resolve the project later.

### Decision

Store only `task_id` on `task_pr_link`. Resolve `project_id` through Team 2 using that task. Do not add `project_id`. Do not add `parent_task_id`. A subtask is correlated by its own task UUID.

A historical "project at the time of the link" snapshot is not part of this decision. Add it only if a later requirement asks for the project assignment as it was when the link was created.

## Recommended relationship summary

| Relationship | Authoritative shape |
|---|---|
| Commit and branch | Many-to-many `commit_branch`. `commit.branch_id` is leftover and non-authoritative |
| Commit and pull request | Many-to-many `commit_pr_link`, unique pair. Unchanged |
| GitHub user and employee | `contributor_identity`, employee optional. Unchanged |
| Employee slots on pull request, review, review metrics, and task link | Optional `employee_id` values. Unchanged |
| Analysis producer | `analyzed_by` opaque string. Unchanged |
| Task and pull request | Optional `task_pr_link` on `task_id` only |
| Project | External. Reached from the task through Team 2. No Team 3 column |
| Expected scope | Child of the pull request. Proposed optional `task_id` citation |
| Actual scope | Child of the pull request. Proposed optional parent expected scope, many snapshots |
| Scope finding | Child of one actual scope. Unchanged |
| Metrics | Many snapshots per pull request. Not one row per pull request |

## ERD recommendation

The implemented diagram in the CDM stays accurate if `commit.branch_id` is drawn as a non-authoritative leftover and `team2_project` stays outside Team 3.

The target diagram, after the proposed revision, drops the leftover pointer and adds the scope and metric links below. Those edges are not in the database today.

```mermaid
erDiagram
  repository ||--o{ commit : contains
  repository ||--o{ branch : contains
  commit ||--o{ commit_branch : membership
  branch ||--o{ commit_branch : membership
  commit ||--o{ commit_pr_link : linked
  pull_request ||--o{ commit_pr_link : linked
  pull_request ||--o{ task_pr_link : "optional task_id"
  team2_task ||--o{ task_pr_link : "uuid ref"
  team2_project ||--o{ team2_task : "Team 2 API only"
  pull_request ||--o{ expected_change_scope : expects
  team2_task |o--o{ expected_change_scope : "optional task_id"
  expected_change_scope ||--o{ actual_change_scope : compared
  pull_request ||--o{ actual_change_scope : observes
  actual_change_scope ||--o{ scope_finding : finds
  pull_request ||--o{ pr_changed_file : evidence
  pull_request ||--o{ pr_metrics : snapshots
  pull_request ||--o{ review_metrics : snapshots
  pr_review |o--o{ review_metrics : "optional review_id"
  change_analysis ||--o{ change_finding : finds
  pull_request ||--o{ change_analysis : analyzes
```

`analyzed_by` stays an attribute of `change_analysis`. It is not an employee relationship in this diagram.

## Future schema changes

Do not include these in `eng001_0003` through `eng001_0007`. They are a later revision, additive except the final drop of `commit.branch_id`.

| Change | Kind |
|---|---|
| Nullable `expected_change_scope.task_id` | Add column. No foreign key |
| Nullable `actual_change_scope.expected_scope_id` | Add foreign key |
| Nullable `actual_change_scope.calculated_at` | Add `timestamptz` |
| Nullable `calculated_at` and `definition_version` on both metrics tables | Add columns |
| Index `(pr_id, calculated_at)` on both metrics tables | Add non-unique indexes |
| Nullable `review_metrics.review_id` | Add foreign key to `pr_review` |
| Drop `commit.branch_id` and its index | Only after writers and readers use `commit_branch` |

No backfill of task ids, project ids, calculation times, or `analyzed_by`. Existing scope and metric rows stay valid with the new columns null.

## Backward compatibility

`eng001_0003` through `eng001_0007` already match these decisions: membership is many-to-many, `branch_id` is nullable, `project_id` is absent, `analyzed_by` is still a string, and metrics are not unique per pull request. Applying that chain does not block the later revision.

Dropping `commit.branch_id` is the incompatible step. It waits until nothing reads it. Adding nullable columns and non-unique indexes does not change existing rows. Downgrade of those future columns is a drop of empty or unused fields. Downgrade must not delete metric snapshots or scope rows to satisfy a new unique key, because this review does not add that key.

SQLite still treats a multi-revision downgrade as non-transactional. PostgreSQL runs one Alembic command in a transaction. That operational note is unchanged.

## Decisions deferred

| Deferred item | Why it can wait |
|---|---|
| Actor kind for service and AI producers | No column currently claims that meaning. `analyzed_by` stays opaque |
| Whether `analyzed_by` will later become a structured actor | Needs a confirmed value set from Team 3 analysis behavior |
| Project-at-link-time snapshot | Team 2 can resolve the current project from `task_id` |
| Unique `(task_id, pr_id)` | Repeat links are possible today. Uniqueness is a product rule, not required for correlation |
| Unique dependency pair | Same situation for components |
| Duration backfill for old `pr_metrics` integers | The unit was not stored. New writers use minutes. Old rows stay unlabeled |
| Fingerprint byte form, patch text, deletes, revision ordering | Still depend on a CT-03 revision |
| Build, deployment, and incident tables | Still outside this schema |

## Readiness

The canonical model is ready for the database upgrade from `eng001_0002` through `eng001_0007`.

The five reviews do not require another migration before that upgrade. `commit_branch`, optional `branch_id`, task-only correlation, opaque `analyzed_by`, unpaired scope tables, and non-unique metric rows are an acceptable current model. The follow-up revision above is additive and can land after the upgrade.

Apply `alembic upgrade head` only with explicit approval. Do not downgrade `neondb` after it contains rows.
