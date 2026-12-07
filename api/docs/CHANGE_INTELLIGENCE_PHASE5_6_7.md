# Change Intelligence Phase 5.6.7 — End-to-End Validation

Phase 5.6.7 validates the existing test recommendation pipeline as one system.
It does not add a discovery, relationship, impact, scoring, or reliability
algorithm.

Schema version: `5.6.7`.

## Pipeline

`Repository snapshot`
→ Phase 5.6.2 test discovery
→ Phase 5.6.3 relationship analysis (`analyze_discovery`, so discovery is not repeated)
→ Phase 5.4 impact analysis
→ Phase 5.6.4 `map_test_impact`
→ Phase 5.6.5 prioritization, using the mapping result already produced
→ Phase 5.6.6 reliability assessment, using the stage results and the impact change summary
→ Phase 5.6.7 envelope

`TestRecommendationPipelineService` is internal. It has no HTTP route, no
persistence, and no UI. Dependency injection is `get_test_pipeline_service` and
`create_test_pipeline_service`.

Supplied stage results are reused. A missing stage is run only when
`run_missing_stages` is true. A repository or revision mismatch stops dependent
stages instead of replacing them with an empty success.

## Contract checks

- Discovery repository and head revision must match the request. Relationship
  analysis must reference that discovery id.
- Relationship, mapping, recommendation, and change-summary identities must
  match the request repository and revisions.
- Failed discovery is passed to relationship analysis, which stays failed.
  Impact mapping and prioritization then stay failed.
- Unresolved, ambiguous, dynamic, and unsupported observations stay observations.
- Direct and transitive mappings stay distinct. Test-case, class, and file
  scopes stay distinct. Recommendation scores and priorities are the Phase
  5.6.5 values.
- Reliability reads those recommendations and does not change scores or
  priorities. An empty or partial result is not reported as high reliability.
- A missing change summary does not create unmapped targets.

## Failure propagation

The envelope status is `failed` when a stage failed, a required stage did not
run, or an identity check failed. It is `partial` when a stage is partial, and
`empty` only when the stages finished without failure or partial results and
produced no recommendations. Each stage report echoes the existing status.

Phase 5.6.6 has no separate failed status. A failed upstream stage makes the
reliability assessment `insufficient_evidence`.

## Determinism and security

Pipeline, discovery, relationship, mapping, recommendation, and reliability
identifiers are compared across repeated runs. They do not include timestamps.
The orchestration module does not call `exec`, `eval`, or `pytest.main`, and it
does not import repository modules.

The product pipeline does not execute repository code or tests. It does not add
an LLM, a live integration, persistence, or a frontend.

## Validation results

Focused Phase 5.6.7 tests: 11 passed. They cover direct function and method
calls, module imports, transitive impact, separate test cases and scopes, weak
and ambiguous observations, dynamic imports, partial and empty discovery,
truncated files, incomplete inventory, unmapped targets, repeated evidence,
missing change summaries, failed stages, identity mismatches, repeated runs,
and the execution boundary.

## Known limitation

The existing Phase 5.4 impact result for this fixture reports incomplete
coverage because some imports remain unresolved. Phase 5.6.4 therefore keeps
impact mapping and prioritization `partial`, and Phase 5.6.6 reliability stays
below `high` even when direct call evidence is present. That is existing stage
behavior and is preserved.
