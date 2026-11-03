# ENG-001 `eng001_0008` deployment preflight

Date: 2026-11-02. Target step: `eng001_0007` → `eng001_0008`.

This check did not run `alembic upgrade` or `alembic downgrade` against Neon. It did not edit `eng001_0001` through `eng001_0007`.

## Live database

A read-only session against the configured database reported:

| Item | Result |
|---|---|
| Database name | `neondb` |
| Host class | `neon.tech` |
| Server | PostgreSQL 18.6 |
| `alembic_version` | `eng001_0007` (one row) |
| `repository` | Present |
| `build`, `build_commit`, `build_pull_request`, `deployment` | Absent |

The session used `SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY`. No rows were written.

`api/docs/eng001-build-deployment-implementation.md` still says the last verified revision was `eng001_0002`. This read-only check supersedes that sentence. The migration file itself does not depend on that older note.

## Checks

| # | Check | Result |
|---|---|---|
| 1 | `eng001_0008.down_revision` is `eng001_0007` | Pass |
| 2 | `eng001_0001` through `eng001_0007` were not edited by this preflight | Pass |
| 3 | Four tables match the models and the canonical data model | Pass |
| 4 | All eight new foreign keys are `ON DELETE NO ACTION` | Pass |
| 5 | Provider ids are unique per repository and provider when present | Pass |
| 6 | A provider name is required when a vendor id is set | Pass |
| 7 | `status` is `VARCHAR(50)` and is not in a check constraint | Pass |
| 8 | Upgrade SQL does not delete or rewrite existing rows | Pass |
| 9 | Offline PostgreSQL SQL was generated and inspected | Pass |
| 10 | Migration tests passed | Pass |

### Revision chain

`eng001_0001` → `eng001_0002` → `eng001_0003` → `eng001_0004` → `eng001_0005` → `eng001_0006` → `eng001_0007` → `eng001_0008`.

`eng001_0008` has one parent. The versions directory is untracked in git, so there is no committed diff for `eng001_0001` through `eng001_0007`. Their file modification times are earlier than `eng001_0008`, and this preflight did not change them.

### Tables created

The migration only creates empty tables and indexes.

| Table | Primary key | Required foreign keys | Nullable foreign keys |
|---|---|---|---|
| `build` | `build_id` UUID | `repository_id` → `repository.repository_id` | None |
| `build_commit` | `build_commit_id` UUID | `build_id`, `commit_id` | None |
| `build_pull_request` | `build_pull_request_id` UUID | `build_id`, `pr_id` | None |
| `deployment` | `deployment_id` UUID | `repository_id` | `build_id`, `commit_id` |

Lifecycle columns match the models: `provider VARCHAR(50)`, vendor id `VARCHAR(255)`, `status VARCHAR(50)`, `started_at` and `finished_at` as `TIMESTAMP WITH TIME ZONE`, `url TEXT`, and naive `created_at` / `updated_at`. `deployment.environment_name` is `VARCHAR(255)`. No service, incident, or RCA table is created.

### Foreign keys

Generated SQL contains `ON DELETE NO ACTION` eight times, once for each new foreign key:

- `fk_build_repository_id`
- `fk_build_commit_build_id`
- `fk_build_commit_commit_id`
- `fk_build_pull_request_build_id`
- `fk_build_pull_request_pr_id`
- `fk_deployment_repository_id`
- `fk_deployment_build_id`
- `fk_deployment_commit_id`

There is no `ON DELETE CASCADE` and no `ON DELETE SET NULL`. `REFERENCES commit (commit_id)` is unquoted, matching the unquoted `commit` table already created by `eng001_0001` on this server.

### Provider identity

| Rule | SQL |
|---|---|
| Build vendor id, scoped to repository and provider | Unique index `uq_build_repository_provider_external` on `(repository_id, provider, provider_build_id)` where `provider_build_id IS NOT NULL` |
| Deployment vendor id, same scope | Unique index `uq_deployment_repository_provider_external` where `provider_deployment_id IS NOT NULL` |
| Vendor id requires a provider name | `ck_build_provider_id_requires_provider` and `ck_deployment_provider_id_requires_provider` |

Rows with a null vendor id are not covered by those unique indexes. The same vendor id may exist in another repository.

`status` appears as a nullable `VARCHAR(50)` column. Neither check constraint mentions `status`.

### Data preservation

The upgrade script is one `BEGIN` / `COMMIT`. It contains no `DELETE`, `DROP TABLE`, `TRUNCATE`, or `ALTER` of an existing table. The only `UPDATE` is:

```sql
UPDATE alembic_version SET version_num='eng001_0008' WHERE alembic_version.version_num = 'eng001_0007';
```

That statement changes the version row only when the current value is `eng001_0007`, which matches the live database. The downgrade in the migration file drops the four new tables. It was not run.

### Tests

`tests/unit/test_phase1_migrations.py`, `tests/unit/test_build_deployment.py`, and `tests/unit/test_eng001_models.py` were run with `DATABASE_URL` set to a placeholder, so they did not use Neon.

Result: 27 passed.

The migration module covers an empty SQLite upgrade to `eng001_0008`, downgrade to `eng001_0007` and then `eng001_0002`, re-upgrade, the existing null-branch downgrade refusal, and offline SQL from `eng001_0002` to head. The `eng001_0007` to `eng001_0008` SQL inspected above was generated separately and was not executed.

## Recommendation

**READY**

Apply with Alembic against `neondb`, from the current revision `eng001_0007`:

`alembic upgrade head`

Do not stamp `eng001_0008`. Do not run the static SQL file in place of Alembic. Do not downgrade Neon as part of this step. Afterward, a read-only check should show `alembic_version = eng001_0008` and the four new tables present and empty.
