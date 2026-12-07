# Change Intelligence Phase 5.6.5 — Test Recommendation & Prioritization

Phase 5.6.5 consumes a Phase 5.6.4 `TestImpactMappingResult` and emits
deterministic test recommendations. It does not discover tests, extract
relationships, traverse dependencies, execute repository code, execute tests,
generate tests, predict failures, or measure coverage.

Schema version: `5.6.5`.

## Evidence points

Points are prioritization weights, not probabilities, durations, risk scores,
or coverage.

| Evidence | Points |
|---|---:|
| Direct function call | 100 |
| Direct method call | 100 |
| Direct class instantiation | 100 |
| Direct symbol reference | 75 |
| Symbol import without call | 65 |
| Direct module import | 60 |
| Non-weak transitive relationship | 45 |
| Weak relationship (confidence `low`, or a limitation containing `weak` or `inferred`) | 25 |

Confidence `none`, and relationship types outside this table, receive no points
and cannot become recommendations.

## Aggregation

A recommendation identity is repository + head revision + test file + scope +
test case + impact type (`direct` or `transitive`).

- Different test cases, class scopes, and file scopes stay separate.
- Direct and transitive impact stay separate recommendations.
- Evidence IDs are deduplicated. Repeating an ID adds nothing.
- Each relationship type contributes its table points once. Extra sites and
  extra dependency paths do not add points.
- The numeric score is the maximum category score. Categories are not summed.
- Every distinct changed path, symbol, relationship, mapping, and evidence
  reference is kept.
- Two or more distinct evidence sites for the governing category may raise
  confidence by one step. Priority is assigned from the original governing
  evidence before that raise.

When several mappings share the maximum score, the governing mapping is the
most conservative one: lower priority label, then lower confidence, then
mapping ID.

## Priority

| Priority | Label | Rule |
|---|---|---|
| P0 | Critical | Direct high-confidence function call, method call, or class instantiation of a changed symbol |
| P1 | High | Direct module import, symbol import, or symbol reference; or a non-weak transitive call, method call, or instantiation |
| P2 | Medium | Another transitive relationship, or a direct call/instantiation whose confidence is only medium |
| P3 | Low | Weak or low-confidence evidence, or a combination that is not unambiguous |

## Ordering

1. Priority P0, P1, P2, P3
2. Score descending
3. Test file path
4. Scope: test case, test class, file
5. Qualified test name
6. Direct before transitive
7. Recommendation ID

Identifiers hash repository, revision, file, scope, test case, and impact type.
They do not include timestamps.

## Completeness

- A complete recommendation result requires complete discovery, complete
  relationship analysis, a complete impact mapping, no inventory or traversal
  gaps, no missing dependency paths, and no unranked observations.
- An empty result is valid only when impact mapping is empty and discovery is
  complete, with relationship analysis complete or empty, and no inventory gaps.
  The explanation states that this does not mean no tests are needed.
- Missing, partial, or failed discovery or relationship analysis, partial impact
  mapping, unresolved observations, and unscored mappings produce `partial` or
  `failed`. They do not produce an empty success.
- Unresolved and ambiguous observations are retained and never recommended.

Every recommendation states that static relationships do not prove behavioural
coverage.
