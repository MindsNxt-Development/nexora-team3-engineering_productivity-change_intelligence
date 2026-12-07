# Change Intelligence Phase 5.5.6 — Risk Assessment Integration

## 1. Scope

End-to-end **internal** orchestration from repository snapshot through overall
risk aggregation into one `ChangeRiskAssessment`.

| Component | Role |
| --- | --- |
| `ChangeRiskAssessmentRunRequest` / `RunResult` | Run contracts |
| `ChangeRiskAssessmentService` | Orchestrator |
| `create_change_risk_assessment_service` / DI | Wiring |

**Not in this phase:** public HTTP API, frontend, PostgreSQL risk persistence,
live integrations, LLM scoring, merge/deploy gates. Test recommendation
contracts begin in Phase 5.6.1 —
[`CHANGE_INTELLIGENCE_PHASE5_6_1.md`](CHANGE_INTELLIGENCE_PHASE5_6_1.md).

## 2. Execution flow

```text
ChangeRiskAssessmentRunRequest
  → RepositoryImpactService
      (snapshot → extraction/graph → impact → optional Phase 4 scope)
  → ContinuousIntegrationProvider (optional, PR-scoped)
  → HistoricalReliabilityProvider (optional)
  → RiskEvaluationInput
  → ChangeRiskAggregationService
  → ChangeRiskAssessmentRunResult
```

## 3. Evidence assembly

| Dimension | Evidence source |
| --- | --- |
| Dependency exposure / complexity / size | Unified impact + change summary |
| Scope deviation | Phase 4 scope via mapping projection |
| CI validation | `ContinuousIntegrationProvider` |
| Historical reliability | `HistoricalReliabilityProvider` |

Rules preserved:

- Missing impact ≠ zero risk
- Missing CI ≠ pass
- Missing historical ≠ clean history
- Unusable / ambiguous / rejected / stale mappings never guessed
- Impact remains executable without task mapping

## 4. Failure handling

Upstream exceptions become orchestration limitations and leave the affected
dimension unscored. Failures are never converted into silent zero-risk scores.

## 5. Fixture aliases (mock only)

Impact mini-repo inventories and CI PR fixtures are mirrored onto selected
PR/historical repository IDs so realistic E2E scenarios share one structural
fixture set without live integrations.
