# Change Intelligence Phase 5.5.5 — Overall Risk Aggregation & Classification

## 1. Scope

Unified **Change Risk Assessment** by aggregating the six independent dimension
evaluators into one `ChangeRiskAssessment`.

| Component | Role |
| --- | --- |
| `ChangeRiskAggregationService` | Orchestration + aggregation |
| `aggregate_overall_risk_score` | Weighted score / level (reused) |
| `compute_risk_evidence_coverage` | Coverage ≥ 70% gate (reused) |
| `get_change_risk_aggregation_service` | DI entry |

**Not in this phase (at authorship):** public API, frontend, PostgreSQL
persistence, LLM scoring, merge/deploy decisions. End-to-end orchestration is
Phase 5.5.6 — [`CHANGE_INTELLIGENCE_PHASE5_5_6.md`](CHANGE_INTELLIGENCE_PHASE5_5_6.md).

## 2. Execution flow

```text
RiskEvaluationInput
  → registry evaluators (6), each independently
  → DimensionRiskAssessment[] (failures → unscored, not zero)
  → ensure all six dimensions present
  → compute coverage + aggregate overall score
  → ChangeRiskAssessment (schema_version 5.5.5)
```

## 3. Weights and formula

Default weights (configurable via `RiskWeightConfig`):

| Dimension | Weight |
| --- | ---: |
| Dependency exposure | 20% |
| CI validation | 20% |
| Historical reliability | 20% |
| Change complexity | 15% |
| Scope deviation | 15% |
| Change size | 10% |

`Overall = Σ(score × weight) / Σ(weights of scored dimensions)`

Unscored dimensions are omitted — never treated as zero.

## 4. Coverage and classification

- Coverage < 70% → `overall_level=insufficient_evidence`, `overall_score=null`
- Coverage ≥ 70% → classify overall score:

| Score | Level |
| ---: | --- |
| 0–24 | low |
| 25–49 | medium |
| 50–74 | high |
| 75–100 | critical |

Insufficient evidence is never classified as Low.

## 5. Confidence and explainability

- Overall confidence = weakest confidence among scored dimensions
- Severity and confidence remain separate
- Explanation lists top weighted contributors and unscored dimensions
- Per-dimension evidence, factors, and limitations are preserved

## 6. Error handling

Evaluator exceptions become unscored dimension assessments with explicit
limitations. Failures never become silent zero-risk scores.
