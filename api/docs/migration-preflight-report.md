# Migration preflight report

Preflight date: 2026-10-30. Target confirmed earlier: empty Neon database `neondb`, PostgreSQL 18.6, schema `public`, no `alembic_version` table.

This preflight did not execute `upgrade` or `downgrade`, did not stamp a revision, and did not change the database, the migration files, the models, or `.env`. Offline SQL was generated only. Credentials are not included.

## Recommendation

**PASS.** `eng001_0001` then `eng001_0002` can initialize this empty database. The generated PostgreSQL script matches the 17 SQLAlchemy models. Execution is a separate, still-unrun step: `alembic upgrade head` against `neondb`. Do not also apply a saved copy of the offline script.

## 1. Migration history

| Revision | Down revision | Role |
|---|---|---|
| `eng001_0001` | none (`<base>`) | Creates the 17 engineering tables. |
| `eng001_0002` | `eng001_0001` | Adds nullable CT-03 columns, replaces two global unique keys, converts three timestamps to `timestamptz`. |

`alembic heads` reports one head: `eng001_0002`.

`alembic history` reports:

```text
<base> -> eng001_0001
eng001_0001 -> eng001_0002 (head)
```

No branch labels and no `depends_on` revisions are set. The live database is before `<base>`.

## 2. Migration dependency validation

`eng001_0001` creates parents before children:

1. `repository`
2. `branch`, `code_component`
3. `commit`, `component_dependency`
4. `pull_request`
5. Pull-request children, including `change_analysis` and `actual_change_scope`
6. `change_finding`, `scope_finding`

Every foreign key names a table created earlier in that list. `change_finding.component_id` is nullable and still references `code_component`, which already exists.

`eng001_0002` depends only on `eng001_0001`. It alters tables created there. It does not create a new table. Its upgrade drops `uq_repository_full_name` and `uq_commit_sha` only after `eng001_0001` has created them, then adds the five scoped unique constraints.

Upgrade of `eng001_0002` is not data-destructive on an empty database. It drops two unique constraints that the same chain has just created, and it changes three empty timestamp columns to `timestamp with time zone`.

Downgrade is destructive once rows exist:

- `eng001_0002` downgrade converts the three timestamps back, restores global uniqueness on `full_name` and `sha`, and drops the CT-03 columns.
- `eng001_0001` downgrade drops all 17 tables, children first.

Offline downgrade SQL from `eng001_0002` to base was generated and not executed. It contains 34 `DROP COLUMN` statements, the five scoped unique drops, restoration of `uq_commit_sha` and `uq_repository_full_name`, and `DROP TABLE` for all 17 tables. Restoring those global unique keys will fail later if two rows share a `full_name` or a `sha`. That failure does not apply to the empty database.

## 3. Model-to-migration comparison

The offline upgrade script was compared with `Base.metadata` for the 17 mapped tables.

| Check | Result |
|---|---|
| Table set | The script creates exactly the 17 model tables, plus `alembic_version`. No extra engineering table. `deployment_metrics`, `incident_pr_link`, `build`, and `deployment` are absent. |
| Columns | Every model column is created. No extra column remains after `eng001_0002`. |
| Types | UUID, `VARCHAR(n)`, `TEXT`, `BOOLEAN`, `INTEGER`, `NUMERIC(5, 2)`, `JSON`, `TIMESTAMP WITHOUT TIME ZONE`, and `TIMESTAMP WITH TIME ZONE` match the models. |
| Nullability | Primary keys and Team 3 foreign keys are `NOT NULL`, except nullable `change_finding.component_id`. `task_pr_link.task_id` is `NOT NULL` and is not a foreign key. Other columns are nullable. |
| Primary keys | Named `pk_<table>` on the model primary-key column. |
| Foreign keys | The 20 model foreign-key names are present. No `ON DELETE` or `ON UPDATE` clause is emitted. PostgreSQL therefore uses `NO ACTION`. |
| Unique constraints after `eng001_0002` | `uq_repository_org_provider_external`, `uq_repository_org_full_name`, `uq_commit_repository_sha`, `uq_pull_request_repository_provider_pr`, `uq_pr_review_pr_provider_review`. |
| Check constraints | None in the models. None in the SQL. |
| Secondary indexes | None in the models. None in the SQL. Primary keys and unique constraints still create their own indexes. |

`committed_at`, `merged_at`, and `submitted_at` are created without time zone by `eng001_0001` and altered to `timestamp with time zone` by `eng001_0002`. The other provider timestamps are added directly as `timestamp with time zone`. Bookkeeping `created_at` and `updated_at` stay without time zone. That is the model state.

`parent_shas` is PostgreSQL `JSON`, matching the model. It is not `JSONB`.

## 4. PostgreSQL SQL generation result

Command, offline only:

```text
alembic upgrade head --sql
```

Result:

| Item | Value |
|---|---|
| Dialect | `PostgresqlImpl` |
| Mode | Static SQL. No connection was opened to run it. |
| Transaction | One `BEGIN` and one `COMMIT`. Alembic reported transactional DDL. |
| Revisions inside the script | Insert `eng001_0001`, then update that row to `eng001_0002`. |
| `CREATE TABLE` | 18, including `alembic_version` |
| `DROP TABLE` | 0 |
| `ALTER TABLE` | 44 |
| Table rewrite or `INSERT` into an application table | None. `batch_alter_table` rendered as `ALTER TABLE` on PostgreSQL. |
| Final version statement | `UPDATE alembic_version SET version_num='eng001_0002' WHERE version_num = 'eng001_0001'` |

The `eng001_0002` portion adds 34 nullable columns, then runs:

```sql
ALTER TABLE repository DROP CONSTRAINT uq_repository_full_name;
ALTER TABLE commit DROP CONSTRAINT uq_commit_sha;
ALTER TABLE repository ADD CONSTRAINT uq_repository_org_provider_external UNIQUE (organization_id, provider, provider_repository_id);
ALTER TABLE repository ADD CONSTRAINT uq_repository_org_full_name UNIQUE (organization_id, full_name);
ALTER TABLE commit ADD CONSTRAINT uq_commit_repository_sha UNIQUE (repository_id, sha);
ALTER TABLE pull_request ADD CONSTRAINT uq_pull_request_repository_provider_pr UNIQUE (repository_id, provider_pull_request_id);
ALTER TABLE pr_review ADD CONSTRAINT uq_pr_review_pr_provider_review UNIQUE (pr_id, provider_review_id);
ALTER TABLE commit ALTER COLUMN committed_at TYPE TIMESTAMP WITH TIME ZONE USING committed_at AT TIME ZONE 'UTC';
ALTER TABLE pull_request ALTER COLUMN merged_at TYPE TIMESTAMP WITH TIME ZONE USING merged_at AT TIME ZONE 'UTC';
ALTER TABLE pr_review ALTER COLUMN submitted_at TYPE TIMESTAMP WITH TIME ZONE USING submitted_at AT TIME ZONE 'UTC';
```

The script was not executed and was not saved into the repository.

## 5. Potential execution failures

| Risk | Applies to empty `neondb` now | Why |
|---|---|---|
| Revision already recorded | No | `alembic_version` is absent. |
| Table already exists | No | `public` has no application tables. |
| Foreign key created before its parent | No | Create order matches the dependencies. |
| Duplicate constraint name at commit | No | `uq_repository_full_name` and `uq_commit_sha` are dropped before the new names are added. |
| Unsupported type on PostgreSQL 18 | No | `UUID`, `JSON`, `NUMERIC`, and `TIMESTAMP WITH TIME ZONE` are supported. |
| `USING col AT TIME ZONE 'UTC'` on existing naive values | No rows to convert | On an empty table the expression still parses. It matters only if naive values are already stored. They are not. |
| Unique constraints with null keys | Does not fail the migration | PostgreSQL treats nulls as distinct. Empty identity columns will not collide. That is existing model behavior, not a script error. |
| Running the offline script and `alembic upgrade head` | Would fail on the second run | Both create the same tables and revision row. Use one path. |
| Downgrade after data exists | Later | Column drops and table drops delete data. Restored global unique keys fail when duplicate `full_name` or `sha` values exist. |

Neon supports this DDL inside a transaction. The statements are ordinary `CREATE TABLE` and `ALTER TABLE` statements. They do not require an extension beyond the installed `plpgsql`.

## 6. Risks and recommendations

These do not block initialization. They remain true after a successful upgrade.

- `organization_id` stays `VARCHAR(255)`, as the current model and `eng001_0002` define it. The Team 1 UUID decision is still open. This migration does not resolve it and should not be edited to do so.
- Foreign keys other than those leading a unique constraint still have no secondary index. Add indexes in a later migration if query volume needs them.
- Branch name and changed-file path stay non-unique. `commit.branch_id` stays required. Patch text, receipts, and `source.revision` stay absent. Those are the open CT-03 decisions, not defects in this chain.
- Do not downgrade `neondb` after it contains rows.
- Do not stamp `eng001_0002` without running the upgrade. The catalog is empty, so a stamp would record a revision and leave the tables missing.

When execution is approved, run `alembic upgrade head` from `api/` so Alembic uses the same `database_url` as the application. That target is `neondb`. Do not point it at `nexora_team3`.

## 7. Final readiness assessment

**PASS.** The chain is linear, the upgrade SQL is valid PostgreSQL 18, foreign keys are ordered, and the finished schema matches the 17 models. The empty `neondb` catalog can receive `eng001_0001` and `eng001_0002` sequentially.

This assessment does not authorize a downgrade, a stamp, or a change to the migrations. The upgrade itself has not been run.
