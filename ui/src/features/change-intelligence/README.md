# Change Intelligence frontend

## Entry points

- Pull request list: `ChangeIntelligencePage.tsx`, route `/change-intelligence`
- Pull request report: `PullRequestReportPage.tsx`, route `/change-intelligence/pull-requests/:prNumber`
- Nav: **Change Intelligence** (`ui/src/components/layout/AppShell.tsx`)
- Mapping Review (Phase 3.3): `MappingReviewPage.tsx` is kept but is not routed or shown in the
  navigation. The mapping review API is unchanged.
- API: `ui/src/services/changeIntelligenceApi.ts`
- Types: `ui/src/types/changeIntelligence.ts`

## Backend docs

- `api/docs/CHANGE_INTELLIGENCE_PHASE3.md` — mapping review API
- `api/docs/CHANGE_INTELLIGENCE_PHASE3_1.md` — PostgreSQL persistence
- `api/docs/CHANGE_INTELLIGENCE_PHASE3_2.md` — decision projection
- `api/docs/CHANGE_INTELLIGENCE_PHASE3_3.md` — this UI
- `api/docs/CHANGE_INTELLIGENCE_PHASE4.md` — task understanding / code-change analysis (backend only; no Phase 4 UI yet)

## Conventions

- API calls go through `apiRequest` / `changeIntelligenceApi` (no ad-hoc fetch in components).
- Shared loading/state primitives live in `ui/src/components/common/`.
- Feature tests use Vitest + React Testing Library beside the page source.
