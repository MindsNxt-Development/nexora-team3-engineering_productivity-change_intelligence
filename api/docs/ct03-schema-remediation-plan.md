# CT-03 schema remediation plan

Date: 2026-10-30. The live baseline is `neondb` at `eng001_0002`, matching the 17 SQLAlchemy models. This plan lists possible later revisions. It does not create a migration.

Any approved change is a new revision after `eng001_0002`. `eng001_0001` and `eng001_0002` stay as applied history. Do not downgrade `neondb` to reshape it.

Group A can be decided by Team 3. Groups B, C, and D wait for the named contract. Group E waits for a later phase even after the first ingestion contract exists.

## A. Team 3 can decide independently

These items do not need a Team 1, Team 2, or Team 5 schema. They still wait for approval of this plan before a migration is written.

### SR-01 Foreign-key indexes

| | |
|---|---|
| Current model | Foreign keys are declared. PostgreSQL did not add indexes for them. The post-migration catalog has 23 indexes, all of them primary-key or unique-constraint indexes. |
| Current field | Unindexed foreign keys include `branch.repository_id`, `commit.branch_id`, `pr_changed_file.pr_id`, `task_pr_link.pr_id`, `commit_pr_link.commit_id`, `commit_pr_link.pr_id`, `code_component.repository_id`, both dependency foreign keys, `pr_metrics.pr_id`, `review_metrics.pr_id`, `change_analysis.pr_id`, both scope `pr_id` columns, `change_finding.analysis_id`, `change_finding.component_id`, and `scope_finding.actual_scope_id`. |
| Required change | `CREATE INDEX` on those columns. No new column and no new table. |
| Reason | Child lookups and parent deletes otherwise scan as data grows. |
| Dependency | None. |
| Owning team | Team 3 |
| Priority | Medium |
| Migration impact | New revision. Online `CREATE INDEX`. No data rewrite. |

### SR-02 Metric cardinality and units

| | |
|---|---|
| Current model | `pr_metrics.time_to_first_review` and `time_to_merge` are nullable integers with no unit. `review_metrics.review_time_minutes` is named in minutes. Neither table is unique on `pr_id`. |
| Required change | Team 3 writes the unit down. If one metric row per pull request is the rule, add a unique constraint on `pr_metrics.pr_id`. The same choice applies to `review_metrics` only after the grain (per pull request, or per reviewer) is chosen. |
| Reason | Aggregates are ambiguous while multiple rows and unnamed units are allowed. |
| Dependency | None for the written unit. Unique constraints should land before calculators write rows. |
| Owning team | Team 3 |
| Priority | Medium |
| Migration impact | Optional unique constraint. No new table. Existing `neondb` has no metric rows that this plan inspected; a precheck is still required before `UNIQUE` if rows appear first. |

### SR-03 Same-repository checks after the branch rule

| | |
|---|---|
| Current model | `commit.repository_id` and `commit.branch_id` are both required. Nothing checks that the branch belongs to that repository. Dependency endpoints are not checked to share a repository. |
| Required change | A `CHECK` or trigger that `commit.repository_id` equals the branch's repository. Dependency scope stays unchanged until Team 3 decides whether dependencies can cross repositories. |
| Reason | A commit can currently point at a branch in another repository. |
| Dependency | D05, because the branch rule may make `branch_id` nullable or add a different parent. Do not add the check before that choice. Listed in group A only for the repository-equality rule Team 3 owns once D05 is closed. |
| Owning team | Team 3 |
| Priority | High after D05. Not before. |
| Migration impact | Constraint only. No new table. |

SR-03 is not an independent migration today. It is listed here so it is not mistaken for a Team 5 table.

## B. Requires Team 1 confirmation

### SR-04 Organization identifier form

| | |
|---|---|
| Current model | `repository.organization_id` `varchar(255)` nullable. |
| Required change | Unknown until the decision register row for D02 and D03 is confirmed. Possible outcomes are a native `uuid` column or a string that is required to be that UUID. Both still have no foreign key to Team 1. |
| Reason | Team 1's identifier is an immutable UUID. The CT-03 draft says opaque string. The live column matches neither a required UUID nor a proven tenant. |
| Dependency | Team 1, Team 5, and the coordinator. |
| Owning team | Team 1 for the identifier. Team 3 for the column change. |
| Priority | Critical |
| Migration impact | Type change on an empty `organization_id` column is straightforward only while no conflicting values exist. Do not backfill a sentinel. Do not drop and recreate `repository`. |

A new organization table is not necessary.

### SR-05 Employee UUID meaning

| | |
|---|---|
| Current model | `created_by`, `merged_by`, and `reviewer_id` are nullable UUIDs. `commit` has no employee UUID. |
| Required change | Document, then enforce in writers, that those columns store `employee.employee_id` and not `user.user_id`. Add `employee_id` on `commit` only if Team 1 wants the link on the commit row rather than on a mapping row. |
| Reason | The two Team 1 identifiers are different. A later writer can fill the wrong one. |
| Dependency | Team 1 confirmation. |
| Owning team | Team 1 |
| Priority | High |
| Migration impact | Maybe one nullable UUID column, or no column if the mapping table in SR-06 is chosen instead. Not both, unless the register says the commit column is a denormalized copy. |

### SR-06 Committer identity

| | |
|---|---|
| Current model | Author and committer name, email, and provider user id live on `commit`. No reusable identity row. No GitHub login column. `repository.owner_login` is the repository owner, not a person. |
| Required change | A Team 3 mapping row with nullable `employee_id`, organization scope, and the provider identity already stored on commits. Include GitHub login only if Team 1 confirms Team 3 should store it. |
| Reason | Unmapped authors must remain stored, and inactive employees must keep their historical UUID. Team 1 asked for this shape and also left the GitHub handle open. |
| Dependency | SR-05 and Team 1 section 9.3. |
| Owning team | Team 1 confirms the match rule. Team 3 would own the mapping rows. |
| Priority | High |
| Migration impact | This is a new table. It is not justified until Team 1 confirms it. Do not copy `employee`, `user`, or `role`. |

### SR-07 Department and team attribution

| | |
|---|---|
| Current model | No `department_id` or `team_id`. |
| Required change | Either no columns, with department and team read from Team 1 at query time, or nullable UUID snapshots on the engineering event that needs point-in-time attribution. |
| Reason | Team 1 overwrites current department and team and has no transfer history. |
| Dependency | Team 1 and Team 3 product choice. |
| Owning team | Team 1 |
| Priority | High for team-level metrics. Not required to store GitHub rows. |
| Migration impact | Zero or two nullable UUID columns. A department or team master table is not necessary. |

## C. Requires Team 5 or coordinator confirmation

### SR-08 Ingestion receipt store

| | |
|---|---|
| Current model | No receipt, delivery id, correlation id, or fingerprint column. |
| Required change | One ingestion table for receipt id, delivery scope, fingerprint, status, canonical type, and canonical UUID. Not a column on all 17 entities. |
| Reason | At-least-once delivery cannot return `duplicate` or survive a crash without it. |
| Dependency | Durable receipt row in the decision register. D01 and D08. |
| Owning team | Coordinator. Team 3 stores it. Team 5 consumes it. |
| Priority | Critical |
| Migration impact | New table. Necessary only after the receipt fields are approved. Team 5's checkpoint store is not copied here. |

### SR-09 Canonical revision

| | |
|---|---|
| Current model | No `source.revision` column. |
| Required change | A revision value on each entity that can be updated, or one revision column on the receipt that points at the canonical row. The comparison function has to be defined before the column type is chosen. |
| Reason | Stale updates cannot be detected. SHA and timestamps are not that order. |
| Dependency | D03 and D05. |
| Owning team | Team 3, with Team 5 acceptance. |
| Priority | Critical |
| Migration impact | New nullable column or a field on SR-08. Do not add it twice. |

### SR-10 Branch identity

| | |
|---|---|
| Current model | `branch.name` is not unique per repository. The composite external id is not stored. |
| Required change | Unique `(repository_id, name)` if D05 says a name is the identity. Store the external id only if D03 says it is not derivable from provider repository id plus name. |
| Reason | Retries can insert duplicate branches. Force-push and rename have no key. |
| Dependency | D03 and D05. |
| Owning team | Team 5 and Team 3 |
| Priority | High |
| Migration impact | Unique constraint, and maybe one string column. A second branch table is not necessary. |

### SR-11 Commit branch

| | |
|---|---|
| Current model | `commit.branch_id` is `NOT NULL`. |
| Required change | Keep it required and require an approved branch reference on the commit payload, or make `branch_id` nullable. |
| Reason | The current CT-03 commit record cannot satisfy the foreign key. |
| Dependency | D05. |
| Owning team | Team 3 |
| Priority | Critical |
| Migration impact | Either no schema change, if the payload gains a branch reference, or a nullability change. Do not invent a placeholder branch row. |

### SR-12 Changed-file identity and snapshot

| | |
|---|---|
| Current model | No unique `(pr_id, file_path)`. No head SHA and no revision on the file row. |
| Required change | Unique path per pull request if the row is the current file. A snapshot key if each head SHA needs its own row. Store the composite external id only if D03 requires it. |
| Reason | File retries duplicate rows. Impact analysis cannot tell which head a row describes. |
| Dependency | D03 and D05. |
| Owning team | Team 5 and Team 3 |
| Priority | High |
| Migration impact | Unique constraint and maybe one SHA or revision column. A parallel file table is not necessary. |

### SR-13 Patch text

| | |
|---|---|
| Current model | `patch_availability` only. |
| Required change | A `patch` column only if D06 allows text, with the approved type and no invented length. If D06 excludes text, no column. |
| Reason | Non-null patch text cannot be stored completely today. |
| Dependency | D06. |
| Owning team | Team 3, accepted by Team 5 |
| Priority | High |
| Migration impact | One nullable column, or none. |

### SR-14 Delete and tombstone

| | |
|---|---|
| Current model | No `deleted_at`. Foreign keys use `NO ACTION`. |
| Required change | Whatever D05 specifies: status column, tombstone timestamp, or physical delete. `ON DELETE CASCADE` is not a default recommendation. |
| Reason | `operation = delete` has no row effect. |
| Dependency | D05. |
| Owning team | Team 3 |
| Priority | High |
| Migration impact | Depends on the decision. A tombstone column is unnecessary if delete is defined as a Team 5 reconciliation that does not remove Team 3 history. |

### SR-15 Pull-request number uniqueness

| | |
|---|---|
| Current model | `number` is not unique. The match key is `provider_pull_request_id`. |
| Required change | Unique `(repository_id, number)` only if D03 adds that identity. |
| Reason | The draft calls the number repository-scoped. The implemented key is the provider id. |
| Dependency | D03. |
| Owning team | Team 5 and Team 3 |
| Priority | Medium |
| Migration impact | One unique constraint if approved. Not required to keep the current provider-id key. |

## D. Requires Team 2 confirmation

### SR-16 Task identifier contract

| | |
|---|---|
| Current model | `task_pr_link.task_id` UUID `NOT NULL`, no foreign key. `link_type` nullable string. |
| Required change | No column change until Team 2 confirms the id. If their id is not a UUID, the column type is a later migration. Do not add a task table. |
| Reason | The column exists so a pull request can point at an external task. The meaning is unconfirmed. |
| Dependency | Team 2 contract. |
| Owning team | Team 2 |
| Priority | High for correlation. Not a GitHub ingestion blocker. |
| Migration impact | None if the UUID is correct. Type change only if Team 2 says otherwise. |

### SR-17 Project id

| | |
|---|---|
| Current model | CT-03 `references.project_id` is not stored. |
| Required change | A nullable external project reference only after Team 2 publishes the identifier. Do not write it to `task_id`. |
| Reason | Project and task are different, and neither shape is confirmed. |
| Dependency | Team 2. |
| Owning team | Team 2 |
| Priority | Medium |
| Migration impact | Maybe one column. Not necessary for the six GitHub entities. |

### SR-18 Expected scope source

| | |
|---|---|
| Current model | `expected_change_scope` stores text `components`, `files`, and `description`. It is not linked to `actual_change_scope` by a foreign key. |
| Required change | Keep Team 2 intent, acceptance criteria, status, and assignees in Team 2. Link an expected-scope row to `task_id` only after SR-16. Add `expected_scope_id` on the actual scope only after Team 3 chooses one-to-one pairing. |
| Reason | The ERD draws the pairing without a column. Intent fields are not in this repository. |
| Dependency | Team 2 for intent content. Team 3 for the pairing column. |
| Owning team | Team 2 and Team 3 |
| Priority | High for change intelligence. Deferred for GitHub ingestion. |
| Migration impact | Possible foreign key. Structured component and file child tables are a further Team 3 choice, not a Team 2 schema copy. |

## E. Deferred

| ID | Change | Why it waits |
|---|---|---|
| SR-19 | `NOT NULL` on draft-required CT-03 columns (`eng001_0003` was deliberately not created) | A zero-null precheck and an approved required-field list |
| SR-20 | Enum `CHECK` constraints for visibility, state, status, and `patch_availability` | D08 value sets |
| SR-21 | Widen `repository.url` or `default_branch` | Only if an approved payload exceeds `varchar(500)` or `varchar(100)` |
| SR-22 | Builds, deployments, and incident links | D09 |
| SR-23 | Read-API tables or projections | D10. No new table is implied. |
| SR-24 | Backfill-only tables | D07 uses the same ingestion schema |

## Priority order

1. SR-04, SR-08, SR-09, SR-11 before any ingestion writer.
2. SR-10, SR-12, SR-13, SR-14 with the same contract revision as D03, D05, and D06.
3. SR-01 when this plan is approved, in parallel with the contract work.
4. SR-05 and SR-06 before person-level metrics.
5. SR-02 before metric writers.
6. SR-07, SR-16, SR-17, and SR-18 when those products are scheduled.
7. SR-19 through SR-24 only in the phase named above.

No item in this list is approved for implementation by the existence of this plan.
