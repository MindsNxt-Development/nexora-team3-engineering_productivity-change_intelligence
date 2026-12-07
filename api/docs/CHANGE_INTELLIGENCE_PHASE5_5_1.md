# Change Intelligence Phase 5.5.1 — Risk Architecture & Canonical Schemas

## 1. Purpose and scope

Define canonical **change risk** schemas, weight configuration, and aggregation
contracts. This phase does **not** implement dimension evaluators, CI/historical
providers, scoring engines, persistence, public API, UI, or LLM analysis.

Risk is **not** impact. Impact (Phase 5.4) remains structural reachability.
Risk assessments must never claim production failure probability.

## 2. Inputs already available vs missing

| Dimension | Available today | Missing (new contracts) |
| --- | --- | --- |
| Dependency exposure | Phase 5.3 graph, 5.4 findings / unresolved notes | Evaluator |
| CI validation | — | `ContinuousIntegrationProvider` |
| Historical reliability | — | `HistoricalReliabilityProvider` |
| Change complexity | 5.4 change summary, symbols, traversal depth | Evaluator heuristics |
| Scope deviation | Phase 4 analysis + 5.4 scope section | Evaluator |
| Change size | 5.4 file/symbol deltas, Phase 4 change summary | Evaluator |

Existing providers (`Organization`, `ProjectTask`, `PullRequest`,
`RepositorySnapshot`) are unchanged. CI/historical protocols are defined but
**not** registered on `ChangeIntelligenceProviders` until implementations exist.

## 3. Dimensions and default weights

| Dimension | Weight |
| --- | --- |
| `dependency_exposure` | 20% |
| `ci_validation` | 20% |
| `historical_reliability` | 20% |
| `change_complexity` | 15% |
| `scope_deviation` | 15% |
| `change_size` | 10% |

Weights are validated by `RiskWeightConfig` (must sum to 1.0). Configurable.

## 4. Core schemas

Module: `app/change_intelligence/schemas/risk.py`

- `RiskDimension`, `RiskConfidence`, `RiskLevel`, `DimensionEvidenceStatus`
- `RiskEvidence`, `RiskFactor`, `DimensionRiskAssessment`
- `RiskEvidenceCoverage`, `ChangeRiskAssessment`, `RiskAssessmentRequest`
- `RiskWeightConfig` + `default_risk_weight_config()`
- Aggregation helpers: `compute_risk_evidence_coverage`, `aggregate_overall_risk_score`
- Provider protocols: `ContinuousIntegrationProvider`, `HistoricalReliabilityProvider`
- Evaluator/aggregator protocols: `DimensionRiskEvaluator`, `RiskAggregationContract`

### Scoring rules encoded in contracts

- Dimension `score` is optional; `scored=False` forbids a numeric score (including 0).
- Missing evidence reduces **coverage**, never injects a zero-risk score.
- Overall assessment requires ≥ **70%** weighted evidence coverage
  (`minimum_weighted_evidence_coverage`).
- Below threshold → `overall_level=insufficient_evidence`, `overall_score=null`.
- Confidence is separate from risk level.
- `claims_production_failure_probability` is always `False`.

## 5. Explicit non-goals (this phase)

- No evaluators / no service orchestration
- No CI or historical provider mocks or live adapters
- No HTTP routes, frontend, persistence, or EP changes

## 6. Next

Phase 5.5.2 implements four repository evaluators (dependency, complexity, scope,
size) — see [`CHANGE_INTELLIGENCE_PHASE5_5_2.md`](CHANGE_INTELLIGENCE_PHASE5_5_2.md).
Phase 5.5.3 CI validation evaluator — see [`CHANGE_INTELLIGENCE_PHASE5_5_3.md`](CHANGE_INTELLIGENCE_PHASE5_5_3.md).
Phase 5.5.4 historical reliability evaluator — see [`CHANGE_INTELLIGENCE_PHASE5_5_4.md`](CHANGE_INTELLIGENCE_PHASE5_5_4.md).
Phase 5.5.5 overall aggregation — see [`CHANGE_INTELLIGENCE_PHASE5_5_5.md`](CHANGE_INTELLIGENCE_PHASE5_5_5.md).
Default overall bands are 0–24 low, 25–49 medium, 50–74 high, 75–100 critical.

Still deferred (approval required): CI / historical evaluators, overall
aggregation into `ChangeRiskAssessment`, public API / persistence.
