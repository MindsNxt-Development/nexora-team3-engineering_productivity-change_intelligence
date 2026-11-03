# PostgreSQL live schema verification

Verification date: 2026-10-30. This check compared the configured PostgreSQL database with the Team 3 SQLAlchemy models and Alembic revisions `eng001_0001` and `eng001_0002`.

The session was opened read-only. Queries used catalog views only: database identity, namespaces, relations, columns, constraints, indexes, extensions, and the presence of `alembic_version`. No table was created or dropped. No column was altered. No row was inserted, updated, or deleted. Alembic upgrade and downgrade were not run. Application code and configuration were not changed. Credentials from `api/.env` were used for the connection and are not recorded here.

## 1. Connection verification

The connection succeeded through the existing `DATABASE_URL` setting.

`default_transaction_read_only` was `on` for the inspection session.

## 2. Database and schema information

| Item | Live value |
|---|---|
| Database name | `neondb` |
| PostgreSQL version | 18.6 (4e5fd08), 64-bit, `aarch64-unknown-linux-gnu` |
| Current schema | `public` |
| `search_path` | `"$user", public` |
| Non-system schemas | `public` only |
| User relations | None. No ordinary tables, partitioned tables, views, materialized views, or sequences exist outside the system catalogs. |
| Extensions | `plpgsql` 1.0 |

`api/.env.example` shows the database name `nexora_team3`. The configured database that answered this check is named `neondb`. That name difference is a target-selection fact. It is not a schema defect inside `public`.

## 3. Current migration revision

`public.alembic_version` does not exist.

The live database has no Alembic revision. It is not at `eng001_0001` and it is not at `eng001_0002`. The repository head remains `eng001_0002`, whose `down_revision` is `eng001_0001`. Those revision files are present in `api/migrations/versions/` and have not been applied to this database.

## 4. Live table inventory

`public` contains no Team 3 tables and no other application tables.

| Expected table | Present in `public` |
|---|---|
| `repository` | No |
| `branch` | No |
| `commit` | No |
| `pull_request` | No |
| `pr_changed_file` | No |
| `pr_review` | No |
| `task_pr_link` | No |
| `commit_pr_link` | No |
| `code_component` | No |
| `component_dependency` | No |
| `pr_metrics` | No |
| `review_metrics` | No |
| `change_analysis` | No |
| `change_finding` | No |
| `expected_change_scope` | No |
| `actual_change_scope` | No |
| `scope_finding` | No |

There is no live primary key, foreign key, unique constraint, check constraint, or index to list. System catalogs were not treated as Team 3 objects.

## 5. Model-to-database comparison

The comparison used the mapped metadata in `app.models` after `eng001_0002`, which is the same 17-table set described by the ERD deviations document and the CT-03 field-mapping document.

| Comparison | Result |
|---|---|
| Tables in the models and absent from the database | All 17 tables listed above |
| Tables in the database and absent from the models | None |
| Columns present in both | None. Column type and nullability cannot differ where the table is absent. |
| CT-03 columns from `eng001_0002` | Defined on the models and in the migration. Not present in the database. |
| ERD tables intentionally omitted from the models | `deployment_metrics` and `incident_pr_link` are absent from the models and absent from the database. |
| Empty modules `build.py` and `deployment.py` | They are not mapped tables, and the database has no `build` or `deployment` table. |

`eng001_0001` would create the original 17 tables, including global uniqueness on `repository.full_name` and `commit.sha`, and timestamp columns without time zone. `eng001_0002` would then add the CT-03 identifier and provider-timestamp columns, drop those two global unique constraints, and add the five scoped unique constraints. Neither shape is present live. The database matches an empty catalog from before `eng001_0001`.

The CT-03 mapping still describes the model columns. It does not describe objects in this database, because those columns were never created here.

## 6. Constraint and index comparison

| Object the models declare | Live database |
|---|---|
| Primary key on each of the 17 tables | Absent with the table |
| Foreign keys listed in `api/tests/unit/test_eng001_models.py` | Absent with the tables. Model foreign keys specify no `ON DELETE` or `ON UPDATE`. |
| `uq_repository_org_provider_external` on `(organization_id, provider, provider_repository_id)` | Absent |
| `uq_repository_org_full_name` on `(organization_id, full_name)` | Absent |
| `uq_commit_repository_sha` on `(repository_id, sha)` | Absent |
| `uq_pull_request_repository_provider_pr` on `(repository_id, provider_pull_request_id)` | Absent |
| `uq_pr_review_pr_provider_review` on `(pr_id, provider_review_id)` | Absent |
| Check constraints | None in the models. None in the database. |
| Secondary indexes beyond primary keys and unique constraints | None in the models. None in the database. |

The earlier audit's index gaps, including unindexed foreign keys, describe the migration files. They are not additional live-database defects. The live database has not reached that schema.

`eng001_0001`'s global unique constraints, `uq_repository_full_name` and `uq_commit_sha`, are also absent. Their absence is expected for an unmigrated database. It does not mean `eng001_0002` has already dropped them.

## 7. Schema discrepancies

| ID | Discrepancy | Evidence |
|---|---|---|
| LV-01 | The configured database has no Team 3 schema. | All 17 model tables are missing. `public` has no user relations. |
| LV-02 | Migration state is behind the repository. | `alembic_version` is absent. Repository head is `eng001_0002`. |
| LV-03 | No column, type, or nullability drift exists inside a shared table. | There is no shared table. Drift of that kind would appear only after a migration. |
| LV-04 | The connected database name is `neondb`. The example configuration names `nexora_team3`. | Catalog `current_database()` versus `api/.env.example`. |

No unexpected Team 3 table, extra column, or conflicting constraint was found.

## 8. Recommended remediation

Do not apply this remediation as part of the current audit.

1. Confirm that `neondb` is the intended Team 3 database before any migration runs. The example file uses a different database name.
2. After that confirmation, apply the existing chain forward from an empty catalog: `eng001_0001`, then `eng001_0002`. That is an `upgrade` to head. It is not a schema redesign.
3. Do not stamp `eng001_0002` onto this database without running the migrations. A stamp would record a revision while leaving the tables missing.
4. Do not downgrade this database. There is no applied revision to reverse.
5. After a future upgrade, repeat a read-only catalog comparison. The expected result is 17 tables, `alembic_version` equal to `eng001_0002`, the five scoped unique constraints, timezone-aware provider timestamps, and no `deployment_metrics` or `incident_pr_link`.
6. Foreign-key indexes and the CT-03 decisions in the canonical-model audit stay separate work. They are not required to explain why this database is empty.

## 9. Confirmation

No database modification was performed. The inspection session was read-only. Alembic was not invoked. No application file except this report was written.
