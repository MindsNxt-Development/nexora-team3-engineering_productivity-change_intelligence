# eng001 PostgreSQL migration verification

Date: 2026-11-02. Target is Neon PostgreSQL 18.6, database `neondb`, from `eng001_0002` to `eng001_0007`.

This verification did not run `alembic upgrade` or `alembic downgrade` against `neondb`. Migrations, models, and the canonical data model were not changed. A read-only session confirmed the catalog. Static PostgreSQL SQL was generated with a placeholder URL.

## Recommendation

**READY** for Neon migration by `alembic upgrade head`.

The upgrade is one transaction. It does not drop existing tables, delete rows, or rewrite business values. `neondb` has no repository, branch, commit, changed-file, or commit/PR rows, and no non-UUID `organization_id`. An isolated PostgreSQL server was not available, so these five revisions were not executed on PostgreSQL in this session. The SQL is ordinary PostgreSQL 18 DDL, and the same chain upgrades and downgrades on SQLite.

## 1. Migration-by-migration review

Order is a single head: `eng001_0002` → `eng001_0003` → `eng001_0004` → `eng001_0005` → `eng001_0006` → `eng001_0007`. `eng001_0001` and `eng001_0002` are unchanged.

| Revision | Upgrade | Downgrade | Data |
|---|---|---|---|
| `eng001_0003` | `repository.organization_id` from `varchar(255)` to `uuid` with `USING organization_id::uuid`. Online, a non-UUID count aborts before the alter | Cast back with `organization_id::text` | No update of values. A bad value fails the cast and rolls the transaction back |
| `eng001_0004` | Create `contributor_identity`. Partial unique index on `(organization_id, provider, provider_user_id)` where the provider user id is not null. Nullable contributor foreign keys on `commit`, `pull_request`, and `pr_review`. No foreign key to Team 1 | Drop those foreign keys and columns, then the index and table | Existing GitHub string columns stay |
| `eng001_0005` | Refuse duplicate branch names, changed-file paths, or commit/PR pairs. Create `commit_branch`. Copy non-null `commit.branch_id` into it and leave the column in place. Drop `NOT NULL` on `commit.branch_id`. Partial unique indexes on branch name and changed-file path. Unique `(commit_id, pr_id)` | Refuse when any `branch_id` is null, without deleting the commit. Then drop the new constraints and `commit_branch` | The copy is an insert. The source column is not cleared |
| `eng001_0006` | Nullable `last_applied_source_revision` on the six engineering tables. Create `ingestion_receipt` with unique `(organization_id, connection_id, delivery_id)` | Drop the receipt table and the six columns | No canonical row is deleted |
| `eng001_0007` | Nineteen non-unique foreign-key indexes | Drop those indexes | No table or column change |

Foreign keys in this chain have no `ON DELETE` or `ON UPDATE`. PostgreSQL uses `NO ACTION`.

`eng001_0005` does not read `contributor_identity`. It follows `eng001_0004` so there is one head. `eng001_0006` follows `eng001_0005` for the same reason.

## 2. Generated SQL findings

`alembic upgrade eng001_0002:head --sql` rendered `PostgresqlImpl`, one `BEGIN`, and one closing `COMMIT`. `batch_alter_table` rendered as `ALTER TABLE`, not a table copy.

Upgrade statements that matter:

- `ALTER TABLE repository ALTER COLUMN organization_id TYPE UUID USING organization_id::uuid`
- `CREATE TABLE contributor_identity`, `commit_branch`, and `ingestion_receipt`
- `INSERT INTO commit_branch ... SELECT gen_random_uuid(), commit_id, branch_id FROM "commit" WHERE branch_id IS NOT NULL`
- `ALTER TABLE commit ALTER COLUMN branch_id DROP NOT NULL`
- Partial unique indexes `uq_branch_repository_name`, `uq_pr_changed_file_pr_id_file_path`, and `uq_contributor_identity_org_provider_user`
- `ALTER TABLE commit_pr_link ADD CONSTRAINT uq_commit_pr_link_commit_id_pr_id UNIQUE (commit_id, pr_id)`
- Nineteen `CREATE INDEX` statements named `ix_*`
- Five `UPDATE alembic_version` statements

The upgrade SQL contains no `DROP TABLE`, `DROP COLUMN`, `DELETE`, or `TRUNCATE`. The only `UPDATE` statements change `alembic_version`.

`gen_random_uuid()` is built into PostgreSQL 13 and later, including 18.6. It appears only in the static script. An online `alembic upgrade` copies rows in Python instead, and still does not update `commit`.

The Python duplicate checks and the null-branch downgrade guard are not in the `--sql` output. They run on an online upgrade or downgrade. Constraint creation still fails closed if duplicates exist, and it does not delete them. Use `alembic upgrade head` rather than executing the static script by itself, so those checks run.

Downgrade SQL drops only `ingestion_receipt`, `commit_branch`, and `contributor_identity`. It sets `commit.branch_id` back to `NOT NULL` and casts `organization_id` back to `varchar(255)`. Do not downgrade `neondb` after commits without a branch exist. The online downgrade refuses that case and does not delete the commit. The static downgrade script does not contain that refusal.

Constraint names are under PostgreSQL's 63-character limit. None collide with `eng001_0001` or `eng001_0002` names. `ALTER TABLE commit` is unquoted, which matches `CREATE TABLE commit` in `eng001_0001`. That statement already ran on this PostgreSQL 18.6 server.

## 3. PostgreSQL test results

| Check | Result |
|---|---|
| `localhost:5432` | No response |
| Docker | Daemon unavailable |
| Isolated PostgreSQL upgrade, inspect, downgrade, and re-upgrade | Not run. No database other than `neondb` was available, and `neondb` was not used as the test target |
| SQLite `eng001_0002` through `eng001_0007`, downgrade to `eng001_0002`, and re-upgrade | Passed (`tests/unit/test_phase1_migrations.py`, 3 tests) |
| SQLite downgrade with a null `commit.branch_id` | Refused. The commit row remained |

Read-only catalog check on `neondb`, session `default_transaction_read_only=on`:

| Check | Result |
|---|---|
| Server | PostgreSQL 18.6 |
| Alembic revision | `eng001_0002` |
| `repository` rows | 0 |
| Non-UUID `organization_id` | 0 |
| `branch` rows and duplicate names | 0 |
| `commit` rows | 0 |
| `pr_changed_file` rows and duplicate paths | 0 |
| `commit_pr_link` rows and duplicate pairs | 0 |

## 4. Schema compatibility

The generated upgrade matches the SQLAlchemy model for this chain:

- `organization_id` becomes `uuid` and stays nullable.
- Contributor, department, and team ids are `uuid` columns without foreign keys. `employee_id` is nullable.
- `commit_branch` is many-to-many with unique `(commit_id, branch_id)`.
- `commit.branch_id` becomes nullable and keeps its foreign key.
- Receipt uniqueness is `(organization_id, connection_id, delivery_id)`.
- Provider timestamps added here (`observed_at`, `sent_at`) are `TIMESTAMP WITH TIME ZONE`. Bookkeeping columns stay `TIMESTAMP WITHOUT TIME ZONE`.
- The nineteen secondary indexes are the foreign keys that are not already the leading column of a unique index.

No model-to-catalog comparison was run on PostgreSQL, because the upgrade was not executed.

## 5. Remaining risks

- `ALTER COLUMN ... TYPE UUID` rewrites `repository`. The table is empty, so the rewrite has no rows to convert. A non-UUID value added before the upgrade aborts the transaction.
- Unique indexes abort the upgrade if duplicate branch names, file paths, or commit/PR pairs appear after this check. They do not delete the duplicates.
- Online and static upgrades both copy `branch_id` into `commit_branch`. With zero commits, the copy inserts nothing.
- Downgrade is not part of the deployment. After any commit is stored with a null `branch_id`, downgrade of `eng001_0005` must stop.
- Partial unique indexes do not treat two null branch names, or two null file paths, as duplicates.
- This session did not execute the SQL on PostgreSQL 18.

## 6. Final recommendation

**READY.**

Run `alembic upgrade head` against `neondb` when deployment is approved. Do not stamp the revision. Do not downgrade that database as part of the deployment. Do not execute the static SQL file in place of Alembic.
