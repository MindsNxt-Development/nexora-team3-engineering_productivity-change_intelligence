# Change Intelligence Phase 4 — Task Understanding and Code Change Analysis

## Scope

Phase 4 adds deterministic, evidence-backed:

1. **Task Understanding** — structured interpretation of Team 2 task evidence.
2. **Code Change Analysis** — comparison of GitHub PR changes against that understanding.

It does **not** implement merge readiness, risk scoring, dependency impact, production intelligence, LLM analysis, or analysis UI.

## Architecture

```text
GET task understanding
  -> ProjectTaskProvider task/project/subtasks
  -> TaskUnderstandingService
  -> TaskUnderstandingResult

GET code-change analysis
  -> ChangeIntelligenceService.get_context (Phases 1–3.2)
  -> usable effective PR→task mapping projections only
  -> TaskUnderstandingService
  -> CodeChangeAnalysisEngine
  -> CodeChangeAnalysisResponse
```

Layers remain separate: source evidence, effective mappings, task understanding, code-change classification, analysis result.

No analysis-result persistence is introduced. Results are computed on read.

## Input data and provenance

| Source | Used fields |
| --- | --- |
| Team 2 task | `title`, optional `description`, `acceptance_criteria`, `dependency_task_ids`, assignee, repositories, parent/subtasks |
| Team 2 project | `project_id`, `name` |
| GitHub PR bundle | title/body, files (path/status/additions/deletions/diff), commits, contributors |
| Phase 3.2 projections | usable `pull_request_task` effective relationships only |

Additive schema fields on `TaskContext`: `description`, `acceptance_criteria`, `dependency_task_ids`.
Additive field on `PullRequestContext`: `body`.

Missing fields are reported as gaps. Analysis never invents acceptance criteria or expected files.

## PR→task association behaviour

Uses Phase 3.2 `mapping_projections`:

| Effective availability | Analysis behaviour |
| --- | --- |
| `available` (automatic or reviewer) | Analyze against that task |
| `unavailable_rejected` | Not used |
| `unavailable_stale_review` | Not used |
| pending / conflict / unresolved | Not guessed |

Optional `task_id` query filters usable mappings. Multiple usable mappings would be analyzed independently; the current Phase 3 model exposes one `pr_task:{repo}:{number}` mapping per PR, so multi-task independence is covered by shared-PR engine tests and dual task-reference fixtures.

## Classification definitions

| Class | Meaning |
| --- | --- |
| `in_scope` | Diff/path evidence overlaps multiple tokens from explicit functional requirements |
| `partially_in_scope` | Weak overlap, or supporting infrastructure with some requirement overlap |
| `out_of_scope` | Diff/path evidence has no defensible requirement overlap |
| `uncertain` | Missing diff, insufficient requirements, or infrastructure without evidenced overlap |

Certainty uses qualitative `high` / `medium` / `low` / `none` — not percentage scores.

## Deterministic rules (summary)

1. Build functional requirements from title, description, acceptance criteria, and subtask titles (not assignment/project context alone).
2. Tokenize requirements; match against file path + diff (+ limited commit-message hints).
3. Explicit path fragments mentioned in requirements can match filenames.
4. Infrastructure paths (`.github/`, docker, lockfiles, etc.) never become pure in-scope solely from filenames.
5. Filename-only evidence without diffs is `uncertain`, not high-certainty in-scope.
6. Identical inputs produce identical classifications.

## Output schemas

Defined in `schemas/analysis.py`:

- `TaskUnderstandingResult`
- `CodeChangeAnalysisResult` / `CodeChangeAnalysisResponse`
- Per-file `FileChangeAnalysis`, `ChangeSummary`, `OverallAnalysis`

Statuses: `complete`, `partial`, `unresolved_mapping`, `incomplete_task_context`, `failed`.

## API contracts

| Method | Path |
| --- | --- |
| GET | `/api/v1/change-intelligence/tasks/{task_id}/understanding` |
| GET | `/api/v1/change-intelligence/contexts/{repository_id}/pull-requests/{number}/analyses/code-change?task_id=` |

Health reports `phase: 4.0` and `analysis: deterministic_task_and_code_change`.

## Mock scenarios

| ID | Scenario |
| --- | --- |
| PR 101 / rich task | In-scope implementation |
| PR 102 | In-scope + infrastructure support |
| PR 103 | Unrelated out-of-scope |
| PR 104 | Mixed in/out of scope |
| PR 105 | Missing diffs → uncertain |
| PR 106 / incomplete task | Title-only task |
| PR 107 | Multi task-reference shared PR evidence |
| PR 108 | Multi-commit / multi-contributor |
| Ambiguous PR 48 | Unresolved mapping; confirm/reject/reopen/stale mapping tests |

## Test coverage

`tests/unit/change_intelligence/test_phase4_analysis.py` covers task understanding, classifications, mapping integration, reproducibility, and API routes.

## Known limitations

- Token/path overlap is not semantic code understanding.
- One primary `pr_task` mapping ID per PR in Phase 3 data model.
- No analysis persistence / history store.
- No frontend for Phase 4.
- No LLM.

## Explicitly deferred (Phase 5+)

Repository dependency impact analysis, deployment risk, production intelligence, root-cause analysis, AI fix/recovery, test recommendations, merge-readiness decisions.

Phase 5.1–5.2 adds the snapshot provider boundary and impact schemas — see [`CHANGE_INTELLIGENCE_PHASE5_1_5_2.md`](CHANGE_INTELLIGENCE_PHASE5_1_5_2.md).
Phase 5.3 structural dependency pipeline: [`CHANGE_INTELLIGENCE_PHASE5_3.md`](CHANGE_INTELLIGENCE_PHASE5_3.md).
Phase 5.4 repository impact & task/PR scope: [`CHANGE_INTELLIGENCE_PHASE5_4.md`](CHANGE_INTELLIGENCE_PHASE5_4.md).
