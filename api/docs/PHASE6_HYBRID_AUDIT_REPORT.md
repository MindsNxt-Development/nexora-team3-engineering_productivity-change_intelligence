# Phase 6 Hybrid POC — Final Audit Report

**Branch:** `feature/poc-dynamic-mock-scenarios`  
**Audit completed:** 2026-12-09  
**Git safety:** No branch switch, commit, push, merge, reset, stash, clean, or discard. Forbidden branch not used.

**Overall verdict:** Hybrid **implementation is complete**. After fixing the Modules 1–12 Contents fan-out timeout, **live private-repo validation PASSes** (mapped PR #31, unmapped PR #5, dashboard provenance). Checks remain conservatively `unavailable` without Checks: Read. Offline suites and frontend typecheck **PASS**.

Machine live evidence: [`PHASE6_LIVE_VALIDATION_EVIDENCE.json`](./PHASE6_LIVE_VALIDATION_EVIDENCE.json).

---

## 1. Requirement-by-requirement status

| # | Requirement | Status | Evidence basis |
|---|-------------|--------|----------------|
| 1 | Real GitHub PAT via encrypted credential store | **PASS** | Org-matched encrypted PAT; live `/user` + repo access succeed in latest run. |
| 2 | Hybrid DI: live PR, snapshot, Checks; mock Team 1/2 | **PASS** | Live providers wired; Team 1/2 mock. |
| 3 | Live GitHub data through Modules 1–12 | **PASS** | Mapped #31 ~22.5s and unmapped #5 ~15.3s; all stages `completed` (see evidence JSON). |
| 4 | Explicit PR→task mapping; unmapped unresolved | **PASS** | #31 → `team2:task:checkout-inventory-reservation`; #5 → `missing`. |
| 5 | Scope / impact / risk / tests / validation / readiness / reports use actual evidence | **PASS** | Live diffs/snapshots; impact `partial` with limitations; readiness `insufficient_evidence` when Checks unavailable. |
| 6 | Missing / truncated / unavailable / incomplete evidence conservative | **PASS** | Checks: Read denied → `unavailable` + “must not be treated as passing”. |
| 7 | Dashboard repo/PR selection, provenance, limitations | **PASS** | Independent selection check + full dashboard for #31 with `github=live`. |
| 8 | Missing credentials/config fail closed — no mock GitHub fallback | **PASS** | `fail_closed_no_client=PASS`. |
| 9 | Mock mode + PR88–PR91, Phase 8.1–8.3, H1 unchanged | **PASS** | Regression suites green; semantic scope not expanded. |

---

## 2. Live timeout root cause and fix (2026-12-09 follow-up)

**Bottleneck:** Module 9 (`tests`) called `TestRelationshipAnalysisService.analyze_discovery` → unscoped `DependencyExtractionService.extract()` → up to **500 Contents API** fetches on a repo with **2203** paths / **418** conventional tests. Profiled hang: **~419 Contents calls / ~168s** during `tests` after `impact` completed in ~28s; overall `asyncio.wait_for(240s)` fired.

**Fixes (without weakening evidence rules):**
1. Scope relationship extraction via `extraction_paths` (PR changed files + discovered test files) on live hybrid.
2. Cap hybrid test discovery Contents snapshots at **40** candidates (limitation recorded).
3. Live snapshot Contents: concurrency **8** + request-scoped content cache.
4. Live extraction safety `max_files=120` if unscoped.
5. Stage timing logs on acceptance pipeline; dashboard selection verified **independently** of Modules 1–12.
6. Module wait bound reduced to **120s** justified by measured post-fix timings (~15–23s/PR), not a blind increase.

**Post-fix live results:** all requirements **PASS**; total script **~73s**.

---

## 3. Files inspected (primary)

| Area | Paths |
|------|--------|
| Credentials | `api/app/services/credential_store.py`, `github_integration_service.py`, `api/app/clients/github_client.py` |
| Hybrid runtime / DI | `providers/hybrid_runtime.py`, `data_mode.py`, `hybrid_mapping.py`, `github_live.py`, `github_live_snapshot.py`, `github_live_checks.py`, `api/dependencies.py`, `api/router.py`, `main.py`, `core/config.py` |
| Modules 1–12 | `services/acceptance_pipeline.py`, `context_assembly.py`, `poc_dashboard.py`, `test_pipeline.py`, `analysis/impact_service.py`, `analysis/test_discovery.py`, `extraction_service.py` |
| UI | `ChangeIntelligencePage.tsx`, `useChangeIntelligenceDashboard.ts`, `changeIntelligenceApi.ts`, types/fixtures/tests |
| Validation | `scripts/phase6_live_hybrid_validation.py`, `docs/PHASE6_LIVE_VALIDATION_EVIDENCE.json`, hybrid/live unit tests |

---

## 4. Missing implementations discovered and fixes applied (this Phase 6 effort)

| Gap | Fix |
|-----|-----|
| Silent hybrid→mock GitHub | Fail-closed `HybridConfigurationError`; no client → no mock GitHub |
| Primary PAT only in multi-connection store | Org-matched `require_hybrid_github_client` |
| Invalid `CI_HYBRID_PR_TASK_MAP` as bare `ValueError` | `require_hybrid_pr_task_mapping` → `HybridConfigurationError` |
| Checks 403 used Members: Read wording | Checks: Read messaging |
| Live hang: full inventory Contents / related-PR fan-out / unbounded test snapshots | Live-only impact path scoping; context prefilter; discovery candidate cap; content-map skip inventory when paths set |
| Module 7 failure → Module 9 unscoped impact re-run | Failed impact shell passed into Module 9 |
| Mock impact scoping regression | Scope changed files only when snapshot is live |
| Hybrid mock test discovery | Live `SnapshotBackedTestDiscoveryProvider` on live snapshot |
| Unfiltered dashboard analysed every open PR | One prefer-mapped PR + limitation |
| `/health` “any connected” = ready | Org-matched client + map validation |
| Live script used wrong client / no auth probe | `require_hybrid_github_client` + early `/user`+repo probe; latest live run **PASS** |
| Snapshot `GitHubAuthError` bubbled as hard stage fail | Conservative PARTIAL + limitations |
| UI report test expected old API shape | Options-object assertion |
| Module 9 unscoped extraction Contents fan-out (~419 calls) | `extraction_paths` scoping + discovery cap + Contents concurrency/cache |

No remaining **implementation** FAIL items for the Phase 6 requirements above. Live private-repo sign-off is recorded in §5 and the evidence JSON. Remaining items are **design limitations** (§8), not credential blockers.

---

## 5. Actual live validation steps and results (latest)

| Step | Result |
|------|--------|
| Credential store | Connected (multi-PAT) |
| Fail-closed without client | **PASS** |
| Hybrid DI live providers | **PASS** |
| Explicit mapping | **PASS** (#31 resolved, #5 missing) |
| Live PR diffs | **PASS** (#31: 13 files, #5: 11 files) |
| Checks conservative | **PASS** (`unavailable`, Checks: Read denied) |
| Dashboard selection (independent) | **PASS** (39 PRs listed; includes #31/#5; `github=live`) |
| Modules 1–12 mapped #31 | **PASS** (~22.5s, all stages completed) |
| Modules 1–12 unmapped #5 | **PASS** (~15.3s, all stages completed) |
| Dashboard presentation #31 | **PASS** (`github=live`, explicit mapping) |
| Total script | **~72.7s**, `errors: []` |

---

## 6. Modules 1–12 results (live)

| Modules | Live #31 / #5 |
|---------|----------------|
| 1–3 Context | completed |
| 4–6 Code change | completed |
| 7 Impact | completed (`partial` — scoped live inventory) |
| 8 Risk | completed (`insufficient_evidence` without Checks) |
| 9 Tests | completed |
| 10 Validation | completed (Checks unavailable conserved) |
| 11 Readiness | completed (`insufficient_evidence`) |
| 12 Report | completed (10 sections) |

---

## 7. Backend / frontend suites, typecheck, build

| Suite | Result |
|-------|--------|
| Backend `tests/unit/change_intelligence` (post-timeout fix) | **712 passed**, 15 skipped |
| Frontend change-intelligence Vitest | **106 passed** |
| Frontend `tsc --noEmit` | **PASS** |

---

## 8. Remaining limitations and risks

1. Checks: Read is still missing on the live PAT → validation/readiness stay `unavailable` / `insufficient_evidence` (by design; must not be treated as passing).
2. Live impact uses PR changed paths only; test discovery Contents snapshots are capped at 40 — incomplete coverage is reported, not invented.
3. Extraction still performs recursive `list_paths` (Git Trees) even when path-scoped; tree calls are cached per revision on the live snapshot provider — residual rate-limit risk on very large repos, far below Contents fan-out.
4. Hybrid may retain mock **validation-record** fixtures; live Checks adapter is separate.
5. Team 1 / Team 2 remain mock; only explicit map links live PRs to tasks.
6. Unfiltered hybrid dashboard analyses one PR only — operators must select a PR filter for other PRs.
7. Multi-PAT stores: hybrid selects the connection whose organisation matches `CI_HYBRID_REPOSITORY` owner; a revoked matching-org token will fail closed even if another org’s token could reach the repo.

---

## 9. Mock mode and previous scenarios preserved

**Confirmed:**

- Default mock mode and Shopcore catalogue **PR 88–91** unchanged (`test_mock_mode_catalog_pr88_to_pr91_unchanged` and mock dashboard assertions).
- Phase **8.1 / 8.2 / H1 / 8.3** unit tests green; semantic scope rules not expanded.
- Fail-closed hybrid behaviour preserved and strengthened (no silent mock GitHub fallback).

---

## 10. Explicit success boundaries

**Claim with evidence:** live mapped #31 + unmapped #5 Modules 1–12; live dashboard provenance; fail-closed hybrid DI; conservative Checks; mock preservation; regression suites above.

**Remaining limitations:** Checks: Read still missing → validation/readiness stay insufficient; discovery Contents capped at 40; impact scoped to PR changed paths on live; Team 1/2 remain mock.

---

*Phase 6 audit report updated after live timeout fix. Mocked GitHub was not used for live PASS.*
