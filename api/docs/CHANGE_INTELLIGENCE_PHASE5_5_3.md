# Change Intelligence Phase 5.5.3 — CI Validation Risk Evaluator

## 1. Scope

Independent **CI validation** dimension evaluator (weight 20%) over normalized
check evidence.

| Component | Role |
| --- | --- |
| `ContinuousIntegrationValidationResult` | Evidence envelope |
| `ContinuousIntegrationCheckEvidence` | Per-check status + provenance |
| `ContinuousIntegrationProvider` | Provider protocol |
| `MockContinuousIntegrationProvider` | Deterministic fixtures |
| `CiValidationEvaluator` | Dimension scorer |

**Not in this phase (at authorship):** historical reliability (now Phase 5.5.4 —
[`CHANGE_INTELLIGENCE_PHASE5_5_4.md`](CHANGE_INTELLIGENCE_PHASE5_5_4.md)),
overall risk aggregation / final level, live GitHub Checks adapter, public API,
PostgreSQL CI persistence, LLM.

## 2. Provider capability gap (inspection result)

Existing GitHub-shaped providers (`PullRequestProvider`, mock PR fixtures) expose
PR/commit/file context only. They do **not** surface:

- Check runs / commit statuses
- Required-check configuration / branch protection
- Workflow conclusions with timestamps and URLs as first-class CI evidence

Phase 5.5.3 therefore introduces an optional `continuous_integration` slot on
`ChangeIntelligenceProviders` and a mock implementation. No live Checks API
client is registered.

## 3. Supported statuses

`passed` | `failed` | `pending` | `cancelled` | `skipped` | `missing`

Missing is incomplete evidence — never auto-promoted to passed or failed.

## 4. Scoring rules (summary)

Thresholds: `RepositoryRiskEvaluatorThresholds` (`ci_*` fields).

- Required failed ≻ optional failed ≻ unknown-requirement failed
- Pending / missing / cancelled / skipped add incomplete-validation points
  (required variants weigh more than optional)
- Stale / mismatched commit SHA adds `ci_stale_check_points`
- Missing required-check configuration adds points + limitation (not invented)
- Duplicate check names collapse deterministically (latest `completed_at`, then `check_id`)
- Score capped at 100; insufficient / unavailable evidence → `scored=False`
- Confidence and coverage stay separate from the numeric score
- Green CI never claims production deployment safety (limitation text)

## 5. Integration

- Registry: five evaluators (four Phase 5.5.2 + `CiValidationEvaluator`)
- DI: `get_continuous_integration_provider`, `get_repository_risk_evaluator_registry`
- Historical reliability remains unregistered

## 6. Package layout

```text
schemas/ci_validation.py
providers/mock_continuous_integration.py
analysis/risk/ci_validation.py
analysis/risk/thresholds.py   # ci_* bands
analysis/risk/registry.py     # + CiValidationEvaluator
api/dependencies.py           # get_continuous_integration_provider
```
