# Nexora Team 3 API — Module 1 (Phases 1–6)

GitHub organisation connection and live engineering-data retrieval with
encrypted local credential storage, pagination and resilient error handling.

## Stack

- Python 3.12+
- FastAPI
- Pydantic / pydantic-settings
- HTTPX
- Cryptography (Fernet)

## Architecture

```
React UI → FastAPI (/api/v1) → GitHub REST API → FastAPI → React UI
```

GitHub is the source of truth. Module 1 does **not** persist repositories,
branches, commits, pull requests, changed files or reviews.

## Phase 1 endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/integrations/github/status` | Connection status |
| POST | `/api/v1/integrations/github/connect` | Validate + store credentials |
| POST | `/api/v1/integrations/github/validate` | Validate stored or provided credentials |
| DELETE | `/api/v1/integrations/github/disconnect` | Remove local credentials |

## Phase 2 endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/repositories` | List connected organisation repositories (live from GitHub) |
| GET | `/api/v1/repositories/{owner}/{repo}` | Repository detail (live from GitHub) |

Query params for list: `page`, `per_page` (max 100), `type`, `sort`, `direction`.

## Phase 3 endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/repositories/{owner}/{repo}/branches` | List branches (live from GitHub) |
| GET | `/api/v1/repositories/{owner}/{repo}/commits?sha={branch}` | List commits for a branch |

Query params: `page`, `per_page` (max 100). Commits require `sha` (branch name).
Repositories, branches and commits are never persisted.

## Phase 4 endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/repositories/{owner}/{repo}/pull-requests` | List pull requests (live from GitHub) |
| GET | `/api/v1/repositories/{owner}/{repo}/pull-requests/{number}` | Pull request detail |
| GET | `/api/v1/repositories/{owner}/{repo}/pull-requests/{number}/files` | Changed files for a PR |
| GET | `/api/v1/repositories/{owner}/{repo}/pull-requests/{number}/reviews` | Reviews for a PR |

Query params for list: `page`, `per_page` (max 100), `state` (`open`\|`closed`\|`all`), `sort`, `direction`.
Files and reviews support `page` / `per_page`. Patch text may be omitted by GitHub for large or binary files.
Pull requests, changed files and reviews are never persisted.

## Phase 5 — Reliability

Phase 5 hardens direct GitHub retrieval without changing API contracts:

- Centralized GitHub status mapping (401 / 403 permission vs rate-limit / 404 / 422 / 429 / 5xx).
- Connection failures → `503 github_unavailable`; timeouts → `504 github_timeout`.
- Bounded retries (default 2) with backoff for transient network errors and GitHub `502/503/504` only.
- No automatic retries for auth, permission, validation, or not-found errors.
- Rate-limit responses may include a `Retry-After` header when GitHub provides one.
- Standardized pagination helpers (`page` ≥ 1, `per_page` ≤ 100, Link-header `has_next`).

## Module 2 — Live PR workflow analytics (Phases 1–2e)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/analytics/repositories/{owner}/{repo}/pr-workflow` | Bounded live PR workflow metrics |

Query params: `from`, `to` (UTC ISO-8601 or `YYYY-MM-DD`; interval `[from, to)`).
Defaults to the last 30 days when omitted.

Includes Phase 1 metrics plus:

- Timeline enrichment diagnostics (`timeline_enrichment`)
- Ready-for-review cycle / first-review timing with created-at fallbacks
- Reopening summary (`reopen_summary`)
- Review-request waiting time (`review_request_wait`)

Full metric definitions, PAT needs, request bounds, and completeness rules:
[docs/MODULE2_PR_WORKFLOW_ANALYTICS.md](docs/MODULE2_PR_WORKFLOW_ANALYTICS.md).

Engineering records are **not** persisted.

### Caching decision

**No application cache is introduced.** Direct retrieval remains correct because:

1. Module 1 is a single-user local prototype with low request volume.
2. GitHub is the mandated source of truth; caching would risk stale engineering data.
3. There is no demonstrated rate-limit pressure requiring a cache layer.
4. Frontend already loads one page at a time (Load More), avoiding full-history fetches.

If rate limits become a practical issue later, prefer a short-lived in-process TTL for
identical list pages — not Redis, Celery, or persistent storage of GitHub records.

## Create a Fine-grained GitHub PAT

1. GitHub → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained tokens**.
2. Click **Generate new token**.
3. **Resource owner**: choose the target **organisation** (or your user, then grant the org access when prompted).
4. **Repository access**: select the repositories Nexora should read.
5. **Organization permissions**:
   - **Members**: **Read-only** (required for `GET /user/memberships/orgs`).
6. **Repository permissions** (for Module 1 browsing):
   - **Metadata**: **Read-only**
   - **Contents**: **Read-only** (branches and commits)
   - **Pull requests**: **Read-only** (PRs, files and reviews)
7. Generate the token and copy it once. Never commit it.

Phase 1 connection flow:

1. UI submits the PAT only (no manually typed organisation login).
2. `GET /user` — proves the PAT is accepted and returns the account login.
3. `GET /user/memberships/orgs?state=active` — discovers active organisation memberships (paginated).
4. `GET /orgs/{login}` — confirms each candidate organisation is reachable with the token.
5. If **one** eligible organisation exists, Nexora selects it automatically and stores the encrypted credential.
6. If **multiple** eligible organisations exist, the API returns `connection_status=selection_required` with organisation options. The UI shows a dropdown; the user selects one and reconnects with the same PAT plus the selected login. Credentials are stored only after that selection.
7. If **none** are eligible, connection fails with a clear error.

Identifying a GitHub user account alone does **not** prove organisation access.

## Generate the encryption key

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put the value in `api/.env` as `CREDENTIALS_ENCRYPTION_KEY`.

## Local setup

```bash
cd api
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env and set CREDENTIALS_ENCRYPTION_KEY
uvicorn app.main:app --reload --port 8000
```

Encrypted credentials are written to `api/data/github_connection.enc` by default.
That file and `api/.env` are gitignored.

## Tests

```bash
cd api
source .venv/bin/activate
pytest
```

The cached scope replay in `tests/fixtures/scope_replay/` fails when a
verdict, hunk role, fulfilment label, or cross-task finding changes. After a
reviewed change, rewrite those expectations with:

```bash
PYTHONPATH=. .venv/bin/python scripts/update_scope_replay_expectations.py
```

## Security notes

- The PAT never appears in API responses.
- The encryption key never leaves server configuration.
- Disconnect deletes the local encrypted file. It does **not** revoke the PAT on GitHub.
- This storage model is for **single-user local development** only. It is not a multi-user secret manager.
