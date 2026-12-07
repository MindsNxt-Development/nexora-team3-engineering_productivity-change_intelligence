# Change Intelligence — Module 11: Readiness & Decision Engine

> **A readiness decision is based on the evidence available. It does not guarantee production safety.** Module 11 never approves, merges, deploys, rolls back, or runs tests. The result carries `claims_production_safety: false` and `performs_automatic_actions: false` as fixed literals.

## 1. Objective

Module 11 answers one question: **can this proposed change proceed, based on the engineering evidence available?** It combines the structured outputs of Modules 1–10 into one deterministic, explainable decision with one of four statuses: `ready`, `conditionally_ready`, `not_ready`, or `insufficient_evidence`.

The decision states:

- what is ready;
- what blocks the change;
- what conditions remain;
- what evidence supports the decision;
- what evidence is missing;
- what needs human attention;
- why the status was chosen.

Module 11 does not repeat any upstream analysis. It does not:

- resolve mappings;
- analyse scope;
- traverse dependencies;
- score risk;
- discover or prioritise tests;
- interpret CI checks.

## 2. Architecture and service flow

| Component | File |
|---|---|
| Contracts and policy | `app/change_intelligence/schemas/readiness.py` (schema version `11.0`) |
| Deterministic decision | `app/change_intelligence/analysis/readiness.py`: `decide_readiness(request)`, a pure function |
| Service | `app/change_intelligence/services/readiness.py`: `ReadinessDecisionService.decide(request)` |
| Dependency injection | `api/dependencies.py`: `get_readiness_decision_service` (FastAPI `Depends`) and `create_readiness_decision_service` (internal/tests) |
| Fixtures | `app/change_intelligence/providers/mock_readiness_fixtures.py` |

Flow:

1. The caller supplies a `ReadinessDecisionRequest`: repository, base/head revisions, PR number, optional task ID, and precomputed upstream results.
2. If `run_missing_stages=true`, the service fetches **only the missing** results, using existing upstream services:
   - `ChangeIntelligenceService.get_context`;
   - `ChangeAnalysisService.analyze_pull_request`;
   - `RepositoryImpactService.analyze`;
   - `ChangeRiskAssessmentService.assess`;
   - `TestRecommendationPipelineService.run`;
   - `ValidationEvidenceService.assess`.

   Supplied results are never re-run. If an upstream service raises, the exception is recorded in `limitations`, and the result stays missing. It is never replaced with a default.
3. `decide_readiness` checks each source's identity, evaluates six dimensions, applies `ReadinessPolicy`, and sets the status by precedence.

This follows the existing Phase 5.6.7 pipeline pattern: precomputed results are preferred, and stage-running is optional.

## 3. Upstream modules consumed (existing contracts, reused as-is)

| Dimension | Module(s) | Contract | Identity checked |
|---|---|---|---|
| `mapping_context` | 1–3 | `AnalysisContext`, including Phase 3.2 `mapping_projections`, `task_association`, `completeness`, `data_quality_issues` | repo, PR number, `head_branch.commit_sha` |
| `scope` | 4–6 | `CodeChangeAnalysisResponse`: task understanding, file classifications, overall scope | repo, PR number, `pull_request_id`. It has no revision, which is verified through the identity-matched context (§12) |
| `impact` | 7 | `UnifiedImpactAnalysisResult` | repo, PR, base, head |
| `risk` | 8 | `ChangeRiskAssessment` | repo, PR, base, head (a missing head counts as unverifiable), `impact_analysis_id` cross-check |
| `tests` | 9 | `TestRecommendationPipelineResult`: discovery, relationships, impact mapping, recommendations, reliability | repo, base, revision |
| `validation` | 10 | `ValidationEvidenceResult` | repo, PR, base, revision, `recommendation_result_id` cross-check |

## 4. Readiness statuses and precedence

| Status | When |
|---|---|
| `not_ready` | At least one **blocker** comes from identity-verified evidence |
| `insufficient_evidence` | No blocker, but at least one **missing-evidence** item exists (missing, unavailable, upstream failed, incomplete, identity mismatch or unverifiable, conflicting, ambiguous, unknown execution) |
| `conditionally_ready` | No blocker and no missing evidence, but at least one **condition** remains |
| `ready` | All six dimensions have identity-verified evidence, with no blockers, missing evidence, or conditions |

The precedence is **blockers > insufficient evidence > conditions > ready**:

- **Warnings never change the status.**
- **A confirmed blocker is never hidden** by missing evidence elsewhere. Both are listed, and the rationale says the missing evidence does not soften the blocker.
- **A good risk score never overrides** a failed required check, a failed recommended test, or a scope blocker.

## 5. Item definitions

| Item | Meaning | Fields |
|---|---|---|
| **Blocker** | Reliable evidence of a condition that prevents proceeding | stable `blocker_id`, dimension, category, severity (`critical`/`high`), description, `blocking_reason`, source module, source result ID, evidence IDs, `suggested_action` |
| **Condition** | A non-critical item that must be handled before or while proceeding | stable `condition_id`, category, description, `reason`, `requires_human_review`, source, evidence IDs, `recommended_action` |
| **Warning** | Informational. Has no effect on status | stable `warning_id`, category, description, source, evidence IDs |
| **Missing evidence** | Evidence whose absence or unreliability prevents a determination | stable `missing_id`, `kind`, category, description, `reason`, source, evidence IDs, `suggested_action` |

Each dimension reports:

- its status: `ready`, `conditional`, `blocked`, or `insufficient_evidence`;
- a summary;
- evidence completeness: `complete`, `partial`, or `unavailable`;
- findings;
- the IDs of its items;
- its source module, result IDs, and evidence IDs.

## 6. Decision policy (`ReadinessPolicy`, version `11.0-default`)

The policy is one code-level object with no rules engine. Its defaults are **Module 11 choices**. Upstream risk weights, bands, coverage minimums, and test priorities are consumed and never changed.

| Setting | Default |
|---|---|
| `risk_blocking_levels` | `[critical]` |
| `risk_blocking_confidences` | `[high, medium]`. A blocking level blocks only at these confidences, and only on a `complete` assessment. Otherwise it becomes a human-review condition |
| `risk_review_levels` | `[high]`: a human-review condition |
| `risk_warning_levels` | `[medium]`: a warning |
| `recommendation_priorities_requiring_evidence` | `[P0, P1]`: direct changed code and directly impacted code |
| `require_task_mapping` | `true` |
| `require_required_check_configuration` | `true` |
| `out_of_scope_blocks` | `true` |

### Rules by dimension

**Mapping & context**
- **Missing evidence:**
  - context missing or identity-mismatched;
  - context completeness `unavailable`;
  - no usable PR→task mapping (pending review, conflict, unresolved, rejected, or stale review);
  - several effective task mappings that disagree;
  - a requested `task_id` that conflicts with the effective mapping;
  - no PR number.
- **Conditions:** a PR→repository or PR→project mapping that isn't effective (human review).
- **Warnings:**
  - partial context;
  - missing components or unresolved references;
  - data-quality issues;
  - a review whose source evidence changed;
  - commit or assignment mappings that aren't effective.
- Mappings are never resolved here, and nothing is inferred from names.

**Scope**
- **Missing evidence:**
  - analysis missing or failed;
  - no confirmed task;
  - no analysis for the mapped task;
  - analysis status `unresolved_mapping` or `incomplete_task_context`;
  - an unusable mapping;
  - task understanding missing or `insufficient`;
  - diff `unavailable`;
  - overall classification `unresolved` or `incomplete`.
- **Blocker:** overall `out_of_scope` with a complete diff and no low-certainty out-of-scope file (`high` severity).
- **Conditions (human review):**
  - out-of-scope with low certainty or a partial diff;
  - partially in scope, or uncertain;
  - out-of-scope or uncertain paths inside an in-scope change;
  - no acceptance criteria;
  - partial diff.
- **Warnings:**
  - requirements not demonstrably covered;
  - gaps in task information;
  - an empty diff.

**Impact**
- **Missing evidence:** missing or failed analysis, or traversal `not_run`.
- **Conditions:**
  - impact `partial`, which is explicitly described as *not* a complete impact analysis;
  - traversal depth- or node-limited, or an incomplete graph;
  - an incomplete inventory;
  - changed files unavailable.
- **Warnings:** unresolved dependencies.
- **Never a blocker.** The impact contract has no severity or criticality (see §12).

**Risk**
- **Missing evidence:**
  - missing, failed, or not implemented;
  - `insufficient_evidence` status or level, or coverage below the minimum;
  - no head revision;
  - `impact_analysis_id` not matching the supplied impact.
- **Blocker, condition, or warning:** set by the existing risk level, according to the policy above.
- **Warnings:** partial status, unscored dimensions, low/none confidence.
- The score and level are shown as-is, explicitly "not a failure probability". Module 11 does not rescore.

**Tests**
- **Missing evidence:**
  - pipeline failed;
  - discovery, relationships, impact mapping, or recommendations missing or failed;
  - reliability `insufficient_evidence`.
- **Conditions (human review):**
  - any stage `partial`;
  - empty discovery;
  - **empty recommendations, which do not mean no tests are required**;
  - reliability `low`.
- **Warnings:** empty relationships or empty impact mapping, reliability not assessed.
- Priorities and confidence are read, never recalculated.

**Validation & CI**
- **Missing evidence:**
  - provider `unavailable`, `failed`, or `not_configured` (missing CI is not passing CI);
  - required-check configuration unknown (this follows the policy setting);
  - a required check that is pending, missing, unavailable, unknown, skipped, or cancelled, or that has no record for this revision;
  - a required check with conflicting or duplicate records;
  - a required check that reports `passed` but has no established execution;
  - traceability not assessed, or assessed for a different recommendation set;
  - a P0/P1 recommendation that is `linked_execution_unknown`, `ambiguous`, or `unresolved`.
- **Blockers:**
  - a required check that `failed` (`critical`);
  - a P0/P1 recommendation that is `covered` with a `failed` result (`high`).
- **Conditions:**
  - an optional check that failed, is pending, missing, cancelled, or conflicting;
  - a failed check whose requirement is unknown (human review, not a blocker);
  - a P0/P1 recommendation that is `linked_not_executed` or has `no_execution_evidence`;
  - a covered result that is not `passed`;
  - a partial CI collection.
- **Warnings:**
  - an optional check skipped;
  - records ignored because of identity;
  - gaps for P2/P3 recommendations;
  - other statuses of unknown-requirement checks.
- Module 10's definitions are used unchanged:
  - only Module 10 `covered` counts as executed evidence for a recommendation;
  - "configured" is never "executed", and "executed" is never "passed";
  - no recommendation is ever linked to a check by inference.

## 7. Evidence and provenance

- `provenance` holds one entry per source module: supplied or generated by the service, result ID, schema version, repo/PR/base/revision, identity status, upstream status, and a short explanation.
- Every item carries its source module, source result ID, and evidence IDs. These include check IDs, execution IDs, source URLs, recommendation IDs, relationship IDs, mapping IDs, impact finding IDs, and risk factor IDs.
- `upstream_confidence` (risk confidence, test-reliability status) and `upstream_evidence_coverage` (risk coverage, validation completeness) are passed through unchanged. They are **kept separate from the status**. No readiness score or derived "decision confidence" is invented.

## 8. Missing and conflicting evidence

- If a source's repository, PR, or revision doesn't match the request, or can't be verified, Module 11 records `identity_mismatch` or `identity_unverifiable` and **does not evaluate its content**. Such a source can neither block nor support readiness, and results from different repositories or revisions are never combined.
- Contradictions are preserved as `conflicting` missing evidence, with both values listed. Examples:
  - a required check reported as failed and passed;
  - risk computed from a different impact analysis;
  - traceability computed for different recommendations;
  - multiple task mappings.
- An ambiguous observation is never promoted to a blocker.
- A missing upstream output is never replaced with a default.

## 9. Determinism

- `decision_id` is a SHA-1 digest of:
  - repository, PR, base, head, and task;
  - status and policy version;
  - the sorted IDs of every blocker, condition, warning, and missing-evidence item.
- Item IDs are digests of dimension, category, and subject. None of these depend on upstream timestamps or random IDs. This matters because Phase 4 analysis IDs are `uuid4`: they appear only in evidence references, never in decision or item IDs.
- Items are sorted by dimension order, then category, then ID. Dimensions keep a fixed order. No current timestamp is used.
- Tests confirm two things:
  - building the same scenario twice, which regenerates the random Phase 4 IDs, produces the same `decision_id` and item IDs;
  - reversing the input order gives byte-identical output.

## 10. API contract

**No public HTTP route was added.** The existing architecture keeps every analysis after Phase 4 internal: Phase 5.3–5.6 impact, risk, and test pipelines, and Module 10, are all marked "no public HTTP route". Readiness depends on all of them, so adding a public endpoint would be an unapproved architectural decision. `get_readiness_decision_service` is ready for a future route (for example, `GET /contexts/{repo}/pull-requests/{number}/readiness`) once that is approved. A test confirms that no `readiness` route exists.

## 11. Test coverage

`tests/unit/change_intelligence/test_module11_readiness_decision.py` has **63 tests, all passing**. They cover:

- **16 scenarios with fixed expected statuses:**
  - ready;
  - conditionally ready with optional validation missing;
  - required-check failure;
  - critical risk;
  - out of scope (real Phase 4 output for PR 103);
  - missing upstream;
  - identity mismatch;
  - ambiguous mapping (real PR 48);
  - partial dependency analysis;
  - incomplete discovery;
  - recommendation linked but not executed;
  - unknown execution result;
  - conflicting validation;
  - low risk with a failed required check;
  - high risk with incomplete evidence;
  - empty recommendations.
- **Policy:**
  - blocker, condition, and warning classification;
  - precedence of blockers over missing evidence;
  - risk confidence gating;
  - risk-impact and traceability cross-reference conflicts;
  - unverifiable revision;
  - task conflicts;
  - policy toggles;
  - P0/P1 versus P2/P3 relevance;
  - pending required checks;
  - failures of checks with unknown requirement.
- **Determinism:** stable IDs across regenerated upstream IDs, independence from input order, ordering.
- **Integration:**
  - real Module 8 aggregation output consumed unchanged;
  - all upstream inputs byte-identical after a decision;
  - real mapping-review **confirm and reject** decisions respected;
  - the service skips supplied stages;
  - the service runs missing stages through the existing services;
  - upstream exceptions recorded;
  - a snapshot-repository end-to-end run;
  - DI wiring.
- **Safety:**
  - no HTTP route;
  - a static scan showing no subprocess, network, `os`, SQLAlchemy, persistence, or LLM imports, and no `exec`, `eval`, merge, approve, or deploy calls;
  - upstream risk thresholds unchanged.

Regression results (local `.venv`, Python 3.12.4):

| Group | Result |
|---|---|
| Module 11 | 63 passed |
| Module 10 | 51 passed |
| Module 9 (Phase 5.6.1–5.6.7) | 141 passed |
| Module 8 (Phase 5.5) | 79 passed |
| Module 7 (Phase 5.4 impact) | 18 passed |
| Module 7 (Phase 5.3 dependencies and graph) | 24 passed |
| Modules 1–6 (Phase 4, context, mapping, normalization, providers, API) | 73 passed |
| Full Change Intelligence, PostgreSQL deselected | 449 passed |
| PostgreSQL (Phase 3.1/3.2) | 3 passed, 1 failed, 7 errors: the existing environment issue (system `alembic` cannot import `psycopg`), unchanged |
| Entire `api/tests` | 1093 passed. The only failures are the same 8 PostgreSQL tests |

## 12. Limitations

- **Mock-only evidence.** No live GitHub, CI, or test-report integration exists. All CI and test-execution evidence comes from fixtures or mock providers.
- **The mock world is fragmented:**
  - PR contexts live in `github:repository:ci-fixture`;
  - snapshot and impact data live in `github:repository:ci-fixture-impact`, at a different head;
  - the CI mock head is `aaaa…`.

  A fully live run through every service therefore cannot describe one coherent PR. Module 11 correctly reports such runs as non-ready rather than combining mismatched evidence. The readiness fixtures pin impact and risk to the real PR identity instead.
- **The Phase 4 contract carries no revision.** Code-change analysis is tied to the head revision only through an identity-matched context for the same PR. Without such a context, scope is `identity_unverifiable`.
- **The impact contract has no severity or criticality.** Impact findings therefore never block. "Critical affected components" are not supported upstream and are not invented.
- `AnalysisContext.base_branch.commit_sha` is a branch tip, not the merge base, so it is not compared with `base_revision`.
- `ChangeRiskAssessment` has optional revisions. A missing head revision makes risk `identity_unverifiable`, which is conservative.
- Recommendation execution evidence depends on Module 10 links and test-execution records. There is no ingestion for these today, so in practice P0/P1 recommendations will usually produce a "no execution evidence" condition.

## 13. Future integration requirements

- Approval of a public readiness route, and its auth model, before exposing one.
- Live GitHub Checks / CI and test-report ingestion to populate Module 10 evidence.
- A coherent fixture or live data set in which context, snapshot, and CI describe the same repository and revision.
- An upstream severity or criticality contract for impact, if impact is ever to block.
- A revision field on the Phase 4 analysis contract.
- Persisting decisions and their history belongs to **Module 12, which was not started**.

## 14. Scope confirmation

Module 11 adds no persistence, migrations, frontend, live integrations, LLM calls, automatic actions, new risk scoring, new test prioritization, new dependency extraction, or new mapping logic. Engineering Productivity and Team 1 / Team 2 ownership boundaries are unchanged. Module 12 was not started.
