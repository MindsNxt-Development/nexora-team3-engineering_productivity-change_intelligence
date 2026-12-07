# Change Intelligence Phase 5.5.2 — Repository Risk Evaluators

## 1. Scope

Implement four **independent** dimension evaluators that consume Phase 5.4
`UnifiedImpactAnalysisResult` evidence:

| Evaluator | Dimension | Weight |
| --- | --- | --- |
| `DependencyExposureEvaluator` | `dependency_exposure` | 20% |
| `ChangeComplexityEvaluator` | `change_complexity` | 15% |
| `ScopeDeviationEvaluator` | `scope_deviation` | 15% |
| `ChangeSizeEvaluator` | `change_size` | 10% |

**Not in this phase (at authorship):** CI validation (now Phase 5.5.3 —
[`CHANGE_INTELLIGENCE_PHASE5_5_3.md`](CHANGE_INTELLIGENCE_PHASE5_5_3.md)),
historical reliability, overall risk aggregation / final risk level, public API,
persistence, LLM.

## 2. Interface

- Runtime context: `RiskEvaluationInput` (`analysis/risk/context.py`)
- Common protocol: `ImpactAwareDimensionRiskEvaluator.evaluate_dimension`
- Registry: `RepositoryRiskEvaluatorRegistry` via
  `get_repository_risk_evaluator_registry` (DI)
- Configurable bands: `RepositoryRiskEvaluatorThresholds`

Evaluators return `DimensionRiskAssessment` only. They never call
`aggregate_overall_risk_score`.

## 3. Scoring rules (summary)

Thresholds live in `analysis/risk/thresholds.py` with documented rationale.

### Dependency exposure

Sum of band points (capped at 100):

- Unique direct dependents (depth == 1)
- Unique transitive dependents (depth ≥ 2)
- Max impact depth
- Unresolved/ambiguous dependency signals
- Incomplete coverage / truncated traversal (+fixed points)

Empty change set with evidence → score **0** (observed absence).
Missing impact payload → **unscored** (not zero).

### Change complexity

Not raw file count. Points from:

- Module-root spread
- Symbol add/mod/delete churn
- Direct vs indirect dependency-touching findings
- Structural uncertainty (unavailable comparisons, unresolved notes, rename peers)

### Scope deviation

Reuses Phase 5.4 / Phase 4 scope section:

- Usable mapping + confirmed classifications → scored
- Missing / ambiguous / rejected / stale / reopened / no-PR → **unscored**
  (never treated as confirmed out-of-scope)

### Change size

Points from file change volume, symbol change volume, and module-root
distribution. Large size is **not** labeled automatic high risk (limitation text).

## 4. Missing evidence rule

`scored=False` with `score=null` whenever required Phase 5.4 inputs are absent.
Missing evidence never becomes a synthetic zero-risk score.

## 5. Package layout

```text
analysis/risk/
  thresholds.py
  context.py
  dependency_exposure.py
  change_complexity.py
  scope_deviation.py
  change_size.py
  ci_validation.py   # Phase 5.5.3
  registry.py
```
