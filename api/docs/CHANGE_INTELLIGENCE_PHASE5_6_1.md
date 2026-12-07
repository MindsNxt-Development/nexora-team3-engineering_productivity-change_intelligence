# Change Intelligence Phase 5.6.1 — Test Discovery Contracts & Schemas

## 1. Scope

Canonical **schemas and contracts** for the future Python Test Recommendation
Engine. No discovery, AST parsing, relationship extraction, recommendation
algorithms, or test execution in this phase.

Approved v1 surface: Python only; pytest and unittest; AST planned for 5.6.2;
recommendations only; no persistence; no LLM.

## 2. Module

`app/change_intelligence/schemas/test_recommendation.py`

### Core types

| Type | Role |
| --- | --- |
| `TestFile` | Candidate/discovered test file + framework + discovery status |
| `TestCase` | Function / method / class test identity |
| `TestDiscoveryResult` | Discovery envelope + coverage |
| `TestCodeRelationship` | Test↔production relationship (strength ≠ confirmed coverage) |
| `TestRecommendation` | Prioritized recommendation (P0–P3) |
| `TestRecommendationCoverage` | Discovery/relationship completeness (not code coverage) |
| `TestRecommendationResult` | Future unified engine output |

### Protocols (unimplemented)

| Protocol | Method |
| --- | --- |
| `TestDiscoveryProvider` | `discover_tests(TestDiscoveryRequest)` |
| `TestRecommendationEngine` | `recommend(TestRecommendationRequest)` |

Registered optionally on `ChangeIntelligenceProviders.test_discovery` in Phase 5.6.2
(`SnapshotBackedTestDiscoveryProvider` via `create_mock_providers`).

## 3. Reused foundations

- `CanonicalContext` (extra=forbid, UTC timestamps)
- Repository/revision string identifiers (same shape as snapshot/impact)
- Qualitative confidence pattern (mirrors impact/risk: high/medium/low/none)
- Evidence-by-reference style used across Phase 5

Not coupled to risk scoring schemas.

## 4. Evidence and confidence semantics

| Concept | Rule |
| --- | --- |
| Strength `strong` | Requires `resolution_status=resolved` |
| Strength `weak` / `ambiguous` | Must not be stored as strong |
| `IMPORTS_MODULE` + symbol id | Cannot claim strong symbol-level proof |
| Confidence | Separate from P0–P3 priority |
| Discovery coverage | Inventory completeness — not line/branch coverage |
| Filename containing `test` | Not sufficient proof of a valid test file |

## 5. Priorities

| Priority | Meaning |
| --- | --- |
| P0 | Directly related to changed code |
| P1 | Related to directly impacted code |
| P2 | Related to transitively impacted code |
| P3 | Broader regression candidate |

Priority is not execution status or a test result.

## 6. Explicit non-goals (this phase)

No AST discovery, no relationship algorithms, no recommendation engine, no test
execution, no public API, no frontend, no persistence, no new dependencies.
