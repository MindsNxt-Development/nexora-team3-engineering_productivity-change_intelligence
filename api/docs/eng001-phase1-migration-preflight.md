# Phase 1 migration preflight

Date: 2026-11-02. Target: Neon PostgreSQL, database `neondb`, schema `public`. The session used for these checks was read only. No migration was executed against `neondb`.

## Live prechecks

| Check | Result |
|---|---|
| `alembic_version` | `eng001_0002` |
| Relations in `public` | 18, including `alembic_version` |
| `repository` rows | 0 |
| Non-null `organization_id` | 0 |
| Non-UUID `organization_id` | 0 |
| `branch` rows | 0 |
| Duplicate non-null branch names per repository | 0 |
| `commit` rows | 0 |
| Commits with null `branch_id` | 0 |
| Commits whose `branch_id` does not match a branch | 0 |
| Commits whose branch belongs to another repository | 0 |
| `pr_changed_file` rows | 0 |
| Duplicate non-null paths per pull request | 0 |
| `pull_request` rows | 0 |
| `pr_review` rows | 0 |
| `commit_pr_link` rows | 0 |
| Duplicate `(commit_id, pr_id)` | 0 |
| `task_pr_link` rows | 0 |
| Orphan branches, pull requests, changed files, reviews, or commit/PR links | 0 |

`eng001_0003` can cast `organization_id` because there is no value to convert. The upgrade still refuses a non-UUID instead of rewriting it. `eng001_0005` can add the unique indexes because there are no duplicate names, paths, or commit/PR links. Existing rows are not deleted to satisfy a constraint.

## Revision order

| Revision | Previous | What it changes |
|---|---|---|
| `eng001_0003` | `eng001_0002` | `repository.organization_id` becomes UUID |
| `eng001_0004` | `eng001_0003` | `contributor_identity` and nullable contributor foreign keys |
| `eng001_0005` | `eng001_0004` | Nullable `commit.branch_id`, `commit_branch`, partial unique indexes, unique commit/PR link |
| `eng001_0006` | `eng001_0005` | `last_applied_source_revision` and `ingestion_receipt` |
| `eng001_0007` | `eng001_0006` | Secondary foreign-key indexes |

`eng001_0005` does not depend on contributor data. It follows `eng001_0004` so the history has one head. `eng001_0006` follows `eng001_0005` for the same reason. Its receipt organization id is a UUID, so the UUID conversion still comes first. `eng001_0001` and `eng001_0002` are unchanged.

## Adjustments from the approved plan

`commit.branch_id` stays, and it becomes nullable. A single nullable column can point at only one branch. `commit_branch` is the membership table: one commit can have many branches, and the pair `(commit_id, branch_id)` is unique. Upgrade copies each current non-null `branch_id` into `commit_branch` and does not clear `branch_id`.

`pr_metrics` is not given a unique key. The report left its grain undecided.

Patch text, tombstones, `project_id`, and an ingestion route are not in these revisions. `patch_availability` remains nullable.

## Receipt scope

`uq_ingestion_receipt_org_connection_delivery` is `(organization_id, connection_id, delivery_id)`.

| Incoming delivery | Database result |
|---|---|
| New key | One insert |
| Same key and same fingerprint | No second insert. The stored `receipt_id` is reused |
| Same key and a different fingerprint | No second insert and no change to the stored fingerprint or canonical row |

A different `connection_id` or `organization_id` is a different delivery key.

## Rollback

Downgrade is safe on an empty database from `eng001_0007` back to `eng001_0002`. `eng001_0005` refuses to downgrade when any commit has a null `branch_id`, and it does not delete that commit. A successful downgrade of `eng001_0005` drops `commit_branch`, including memberships that were not copied from `branch_id`.

PostgreSQL runs one Alembic command inside a transaction, so a refused `eng001_0005` downgrade rolls the command back. SQLite treats DDL as non-transactional, so revisions before that refusal can remain applied. Do not downgrade `neondb` after it contains rows that must be kept.

## Recommendation

The prechecks pass. The revisions are ready to apply with `alembic upgrade head` after explicit approval. They were not applied in this implementation.
