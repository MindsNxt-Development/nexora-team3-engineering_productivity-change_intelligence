# Nexora Team 3 UI — Module 1 (Phases 1–6)

React + TypeScript + Vite frontend for GitHub organisation connection and
live repository / branch / commit / pull-request browsing.

## Screens

- **Connection** (`/`): fine-grained PAT form, organisation discovery/selection,
  connect / disconnect, live status
- **Repositories** (`/repositories`): org repositories, branches & commits,
  pull requests, changed files and reviews
- **Analytics** (`/analytics`): Module 2 PR workflow metrics for one selected
  repository and date range (cycle/first-review with basis labels, reopening,
  review-request waiting, data-quality diagnostics)

All data is loaded through FastAPI only. The UI never calls GitHub and never
receives the PAT back from the API.

## Local setup

```bash
cd ui
npm install
npm run dev
```

Vite proxies `/api` to `http://127.0.0.1:8000`.

Optional `ui/.env.local`:

```bash
# Leave empty to use the Vite proxy (recommended for local development).
VITE_API_BASE_URL=
```

## Scripts

```bash
npm run dev
npm run build
npm run typecheck
npm test
```

## Manual smoke checklist

With backend on `:8000` and frontend on `:5173`:

1. Open Connection → connect with a fine-grained PAT (or confirm existing status).
2. Open Repositories → list loads, Refresh works, pagination works if needed.
3. View branches → select a branch → commits load; Load more commits if available.
4. View pull requests → filter Open / Closed / All → select a PR.
5. Confirm changed files + optional patch preview; reviews list or empty state.
6. Open Analytics → select repo + date range → Load metrics.
7. Confirm cycle / first-review cards show Ready-for-review vs Created-at fallback counts.
8. Confirm reopening panel (zero vs unavailable) and review-request wait panel.
9. Confirm supporting table basis labels, reopen count, req-wait column, warnings.
10. Resize to a narrower viewport; confirm layout remains usable.
11. Disconnect on Connection → Repositories/Analytics show the connect prompt.
