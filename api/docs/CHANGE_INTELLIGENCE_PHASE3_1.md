# Change Intelligence Phase 3.1 — PostgreSQL Persistence

## Architecture

| Product | Database | Migrations |
| --- | --- | --- |
| Engineering Productivity | SQLite (`api/data/nexora.db`) | `api/alembic/` |
| Change Intelligence | PostgreSQL (`nexora_ci`) | `api/app/change_intelligence/persistence/alembic/` |

The databases do not share engines, sessions, models, or migration streams.

## Docker (local development)

```bash
# From repository root
docker compose -f docker-compose.ci.yml up -d
docker compose -f docker-compose.ci.yml ps
```

Defaults:

- Database: `nexora_ci`
- User: `nexora_ci`
- Password: `nexora_ci_dev` (development only)
- Host port: `5433` (configurable via `CI_POSTGRES_PORT`)
- Volume: `nexora_ci_postgres_data`
- Health check: `pg_isready`

Example env (see `.env.ci.example` and `api/.env.example`):

```bash
CI_DATABASE_URL=postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci
CI_MAPPING_STORE_BACKEND=postgresql
```

Never commit production credentials. Application logs redact passwords from URLs.

## Configuration

| Variable | Purpose |
| --- | --- |
| `CI_DATABASE_URL` | SQLAlchemy URL (`postgresql+psycopg://...`) |
| `CI_MAPPING_STORE_BACKEND` | `memory` \| `postgresql` \| `auto` |
| `CI_DATABASE_POOL_SIZE` | Pool size |
| `CI_DATABASE_MAX_OVERFLOW` | Overflow connections |
| `CI_DATABASE_POOL_TIMEOUT_SECONDS` | Pool timeout |

Rules:

- `auto` uses PostgreSQL when `CI_DATABASE_URL` is set, otherwise memory.
- `APP_ENV=production` requires PostgreSQL and rejects the in-memory store.
- There is no silent fallback from PostgreSQL to memory when PostgreSQL is configured.

## Migrations

From `api/`:

```bash
export CI_DATABASE_URL=postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci
alembic -c app/change_intelligence/persistence/alembic.ini upgrade head
alembic -c app/change_intelligence/persistence/alembic.ini current
alembic -c app/change_intelligence/persistence/alembic.ini downgrade base
```

Do **not** run these commands against EP SQLite. EP continues to use `api/alembic.ini`.

## Schema

### `ci_mapping_reviews`
Mapping review records, source snapshots, candidates, status, current override id, fingerprints, source-change flag, optimistic `version`, timestamps.

### `ci_mapping_overrides`
Human-approved/corrected targets, reviewer metadata, rationale, decision id, timestamps.

### `ci_mapping_history`
Append-only decision history with previous/new statuses and overrides, action, reviewer metadata, rationale, source fingerprint, optional `idempotency_key`, timestamps.

## Transaction behaviour

- Confirm / reject / correct / reopen call `apply_decision`, which updates the review row and inserts history in one transaction (`SELECT … FOR UPDATE`).
- Optimistic concurrency: `expected_version` must match the stored version or the API returns `409 ci_mapping_version_conflict`.
- Idempotency: repeating the same `idempotency_key` returns the prior result and does not duplicate history.
- Source refresh preserves human overrides and may set `source_changed_since_review`; reopen remains explicit.

## Connectivity check

Startup initialises CI PostgreSQL only when the resolved backend is `postgresql`. Failure raises `ChangeIntelligenceDatabaseError` (`503 ci_database_unavailable`).

## Tests

```bash
# CI package (includes memory Phase 1–3 tests; Postgres tests skip if DB is down)
cd api && pytest tests/unit/change_intelligence -q

# Force Postgres URL for Phase 3.1 tests
CI_DATABASE_URL=postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci \
  pytest tests/unit/change_intelligence/test_phase31_postgres.py -q
```

## Deployment limitations

- Local Docker Compose is the supported development bootstrap.
- Production must supply a managed PostgreSQL instance and run CI migrations in the deploy pipeline separately from EP migrations.
- In-memory store remains available for isolated unit tests only.
