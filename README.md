# Nexora Team 3 — Engineering Productivity & Change Intelligence

## Current milestone

**Module 1 complete (Phases 1–6):** GitHub organisation connection and live
repository / branch / commit / pull-request / changed-file / review retrieval,
with resilient pagination and error handling.

Module 2 analytics (DORA, productivity metrics, Change Intelligence, RCA) are
**out of scope** for this milestone.

## Architecture

```
React (Vite) → FastAPI (/api/v1) → GitHub REST API → FastAPI → React
```

- GitHub is the source of truth.
- Engineering records are **not** persisted in PostgreSQL, SQLite, JSON files, Redis or caches.
- The browser never talks to GitHub and never receives the PAT.

## Quick start

### 1. Backend

```bash
cd api
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Paste the key into api/.env as CREDENTIALS_ENCRYPTION_KEY=
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check: http://127.0.0.1:8000/api/v1/health

### 2. Frontend

```bash
cd ui
npm install
npm run dev
```

Open http://127.0.0.1:5173 (or http://localhost:5173). Vite proxies `/api` to the backend.

### 3. Connect an organisation

1. Create a **fine-grained** GitHub PAT authorised for the target organisation.
2. Required permissions:
   - **Organisation → Members: Read**
   - **Repository → Metadata: Read**
   - **Repository → Contents: Read** (branches / commits)
   - **Repository → Pull requests: Read** (PRs / files / reviews)
3. Enter only the PAT in **Connection**. Nexora discovers eligible organisations.
4. If multiple organisations are eligible, choose one from the dropdown.
5. Use **Repositories** to browse live data. **Disconnect** removes the local encrypted credential file (it does not revoke the GitHub PAT).

## Module 1 capabilities

| Area | Behaviour |
|---|---|
| Connection | PAT validate, org discovery/selection, encrypted local store, disconnect |
| Repositories | Live org repo list + detail metadata |
| Branches / commits | Branch list (protected flag), commits for selected branch |
| Pull requests | Open / Closed / All filters, PR detail, draft/merged indicators |
| Changed files | Status, +/- counts, optional patch preview |
| Reviews | Reviewer, state, body, submitted time |
| Reliability | Pagination (`page`, `per_page` ≤ 100), rate-limit / auth / timeout handling |

## Credential storage (local prototype)

- Credentials are encrypted with Fernet and stored in `api/data/github_connection.enc`.
- The Fernet key lives only in `CREDENTIALS_ENCRYPTION_KEY` inside `api/.env`.
- Neither the key nor the encrypted file is committed to Git.
- Suitable for **single-user local development** only.

## Project layout

```
api/app/
  api/v1/           # HTTP routes (integrations, repositories, health)
  clients/          # GitHub REST client
  core/             # Settings, security, exceptions
  schemas/          # Pydantic contracts
  services/         # Connection, credential store, repository service
ui/src/
  features/github-connection/   # Connection screen
  features/repositories/        # Repositories / branches / PRs
  services/                     # FastAPI client layer (never GitHub)
```

## Tests

```bash
# Backend
cd api && source .venv/bin/activate && pytest

# Frontend
cd ui && npm test && npm run typecheck && npm run build
```

## Security

- Never put a GitHub PAT in frontend env vars or source code.
- Never commit `.env` files or `*.enc` credential files.
- API responses never include the PAT, encryption key, or ciphertext.
- Credentials are redacted from server logs.

## Known limitations

- Single-user local credential file (not a multi-tenant secret manager).
- GitHub may omit patch text for large or binary files.
- No application cache (by design for Module 1).
- No Module 2 analytics in this milestone.
