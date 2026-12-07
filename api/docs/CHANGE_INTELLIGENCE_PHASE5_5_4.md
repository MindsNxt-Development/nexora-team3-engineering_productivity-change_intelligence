# Change Intelligence Phase 5.5.4 — Historical Reliability Risk Evaluator

## 1. Scope

Independent **historical reliability** dimension evaluator (weight 20%) over
normalized historical engineering events.

| Component | Role |
| --- | --- |
| `HistoricalReliabilityEvent` | Per-event evidence |
| `HistoricalReliabilityResult` | Observation-window envelope |
| `HistoricalReliabilityProvider` | Provider protocol |
| `MockHistoricalReliabilityProvider` | Deterministic fixtures |
| `HistoricalReliabilityEvaluator` | Dimension scorer |

**Not in this phase (at authorship):** overall risk aggregation (now Phase 5.5.5 —
[`CHANGE_INTELLIGENCE_PHASE5_5_5.md`](CHANGE_INTELLIGENCE_PHASE5_5_5.md)),
live monitoring / deployment / incident integrations, public API, PostgreSQL
persistence, LLM.

## 2. Inspection result

Prior to this phase:

- Risk schemas defined a thin `HistoricalReliabilitySummary` + protocol stub only.
- No historical provider was registered on `ChangeIntelligenceProviders`.
- No durable historical event store existed (and none is added here).
- Component identity available for association: changed file paths, symbol
  `module_id` / `file_path`, impact finding paths — from Phase 5.4 impact only.

## 3. Supported event types

- `historical_ci_failure`
- `deployment_failure`
- `rollback`
- `production_incident`

## 4. Component association

Only **explicit** associations are scored:

| Kind | Rule |
| --- | --- |
| `exact_path` / `module_id` | Intersection with affected component identifiers |
| `explicit_prefix` | Affected path starts with a declared prefix |
| `repository_only` / `unassociated` | Never counted against the change |

No name-based or metadata inference.

## 5. Recency and sample size

- Recency multipliers: ≤30d full, ≤90d reduced, older further reduced
  (`hr_*` thresholds).
- `sample_sufficient=False` → unscored.
- Clean history (zero associated events) scores **0** only when examined sample
  meets `hr_minimum_examined_for_clean_score`.
- Duplicates collapse by `(event_type, source_id, occurred_at)`.

## 6. Scoring limitations

- Historical failures do **not** imply the current change will fail.
- No causal claims; no production failure probability.
- Confidence and coverage stay separate from the numeric score.
- Missing / unavailable / insufficient evidence → `scored=False`.

## 7. Integration

Registry includes all **six** dimension evaluators. Optional
`historical_reliability` on the provider bundle +
`get_historical_reliability_provider` DI. No overall aggregation.
