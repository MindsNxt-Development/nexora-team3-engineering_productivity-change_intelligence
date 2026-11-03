# Database target verification

Verification date: 2026-10-30. This check identifies which PostgreSQL database the Team 3 application and Alembic would use. It does not change configuration or the database.

No `.env` file was edited. No database was created. Migrations were not run, and no revision was stamped. Application code was not changed. Passwords, tokens, and connection strings are not recorded here.

## Configuration loading flow

`api/app/core/config.py` defines one settings field, `database_url`. Pydantic Settings loads it with this precedence, highest first:

1. A value passed to the `Settings()` constructor. The application does not pass one.
2. The process environment variable `DATABASE_URL`.
3. The file `api/.env`, configured as `env_file` on `Settings`. The path is the `api/` directory that contains `app/core/config.py`.
4. There is no default. Missing `DATABASE_URL` fails settings creation.

`api/.env.dev` is not read. That file is not present in `api/`.

`api/app/core/database.py` imports `settings` and creates the SQLAlchemy engine with `create_engine(settings.database_url)`. There is no second URL and no database name written in that module.

During this check the process environment did not have `DATABASE_URL` set. The effective value therefore came from `api/.env`.

Pytest is a separate path. `api/tests/conftest.py` calls `os.environ.setdefault` with the example URL whose database name is `nexora_team3` before tests import settings. Because an environment variable outranks `api/.env`, the test run uses that placeholder when `DATABASE_URL` is unset. The application and Alembic do not use `conftest.py`.

## Effective database target

| Source | Present | Database name | Host class |
|---|---|---|---|
| Process environment `DATABASE_URL` | Not set | — | — |
| `api/.env` | Yes. The only key is `DATABASE_URL`. | `neondb` | `neon.tech` |
| `api/.env.dev` | No | — | — |
| `api/.env.example` | Yes. Placeholder only. | `nexora_team3` | `localhost` |

The settings object, loaded with no `DATABASE_URL` in the process environment, selects database **neondb**.

A read-only connection with that setting reported `current_database()` as `neondb`. `pg_database` on that server lists `neondb`, `postgres`, `template0`, and `template1`.

The URL scheme in `api/.env` is `postgresql`, without an explicit `+psycopg` driver suffix. The example file uses `postgresql+psycopg`. The live connection still succeeded. The database name does not come from the driver suffix.

## Alembic database target

Alembic uses the same settings object as the application.

`api/migrations/env.py` replaces the Alembic URL with `settings.database_url` before an online migration. The offline path passes that same settings URL. Both paths therefore target **neondb** when `DATABASE_URL` is unset in the process environment and `api/.env` is the file inspected here.

`api/alembic.ini` contains `sqlalchemy.url` with database name `nexora_team3` and a localhost placeholder. The comment in that file says `env.py` replaces it. The ini value is not the runtime target.

## Why the earlier check connected to neondb

The live-schema check imported application settings and opened `settings.database_url`. With no `DATABASE_URL` environment variable, that URL is the one stored in `api/.env`. Its database name is `neondb` on a Neon host. The connection was not using `api/.env.example`, `api/alembic.ini`, or the pytest placeholder.

## neondb versus nexora_team3

`nexora_team3` is the documented example name. It appears in:

- `api/.env.example`
- the placeholder `sqlalchemy.url` in `api/alembic.ini`
- the pytest fallback in `api/tests/conftest.py`

It is not the name in `api/.env`.

On the configured Neon server, `nexora_team3` is not a database. It is absent from `pg_database`. A read-only connection attempt that kept the configured host and credentials and changed only the database name to `nexora_team3` was rejected because that database does not exist. No database was created.

`neondb` is the actual configured database. The earlier verification found it empty: no application tables and no `alembic_version`.

## Setting that controls the target

| Item | Value |
|---|---|
| File | `api/.env` |
| Setting | `DATABASE_URL` |
| Loaded by | `database_url` on `Settings` in `api/app/core/config.py` |
| Consumed by | `create_engine` in `api/app/core/database.py` and `settings.database_url` in `api/migrations/env.py` |
| Effective database name | `neondb` |

An exported `DATABASE_URL` would override `api/.env` for both the application and Alembic. None was set while this check ran.

## Recommended next action

Treat `neondb` as the configured Team 3 database. `nexora_team3` is an example name and does not exist on this server.

Before any migration, confirm that this Neon project is the intended Team 3 environment. Its `public` schema is empty, so an approved `upgrade` to `eng001_0002` would be the first schema creation there. Do not point that upgrade at `nexora_team3` unless a later, separate change creates that database and updates `api/.env`. Do not stamp a revision onto `neondb` without applying the migrations.

No migration should run until that confirmation is explicit.

## Confirmation

No database changes were made. The inspection session was read-only. The probe of the name `nexora_team3` only attempted a connection and did not create a database. Configuration files and application code were not modified.
