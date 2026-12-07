# Change Intelligence Phase 5.6.6 — Coverage, Confidence & Reliability

Phase 5.6.6 reads Phase 5.6.2 discovery, Phase 5.6.3 relationship analysis,
Phase 5.6.4 impact mapping, and Phase 5.6.5 recommendations. It does not
rerun those stages when their results are supplied, and it does not change
Phase 5.6.5 scores or priorities.

Schema version: `5.6.6`.

The assessment reports five separate judgments:

- discovery completeness
- relationship-analysis completeness
- impact-mapping completeness
- per-recommendation confidence, copied from Phase 5.6.5
- overall recommendation reliability

None of these is measured line coverage, branch coverage, execution coverage,
or a failure probability.

## Discovery

Counts are copied from `TestDiscoveryCoverage`. Paths are taken from the
discovery result and from per-file status:

- `complete`: upstream complete, at least one test case, and no parse, missing,
  unsupported, truncated, framework, or empty-file gaps
- `empty`: upstream empty, or complete discovery that finished with no test cases
  and no gaps. This is empty but complete discovery, not proof that no tests exist
- `partial`: upstream partial, or any gap above
- `failed`: upstream failed
- `not_performed`: the result is missing or not implemented

Truncated files are files whose limitations or explanation contain `truncated`.
They are listed separately from other unsupported files.

## Relationships

Resolved relationship counts come from `TestRelationshipCoverage`. Observations
are deduplicated by observation id.

- No relationship after a complete or empty analysis is not proof that a test
  is irrelevant.
- Unresolved, ambiguous, and unsupported dynamic observations stay observations.
- A failed result and a missing result stay distinct from both of those.

Any unresolved, ambiguous, or dynamic observation makes relationship
completeness `partial`.

## Impact mapping

Direct and transitive counts are taken from the mapping list. Missing
dependency paths, inventory gaps, and traversal gaps come from mapping coverage.
Changed production files and symbols come from `BaseHeadChangeSummary` when it
is supplied. A target is mapped only by an exact path or an exact symbol id
(or the same symbol name on the same path). Filename or name similarity is not
used. Test-support paths are not treated as production targets.

An unmapped target does not mean that target has no tests. If no change summary
is supplied, unmapped targets are not invented and high reliability is withheld.

## Recommendation confidence

Each assessment copies the recommendation id, score, priority, and confidence.
Evidence quality is:

- `weak` when confidence is low
- `transitive` when the impact type is transitive
- `direct_module` when the only relationship type is a module import
- `direct_symbol` otherwise

Distinct evidence sites are unique evidence ids. Repeated ids do not increase
the count and do not raise confidence. Phase 5.6.5 already applied its one-step
confidence rule.

## Overall reliability

The status starts at `high`. The strongest matching cap wins.

| Cap | When it applies |
|---|---|
| `insufficient_evidence` | A required result is missing; identity does not match; discovery, relationship analysis, impact mapping, or recommendations failed; or there are no recommendations because an upstream stage is partial, failed, or missing |
| `low` | Discovery, relationships, impact mapping, or recommendations are partial; three or more unresolved, ambiguous, or dynamic observations; or every recommendation is low confidence |
| `medium` | Any blocking observation; a missing dependency path; incomplete inventory or traversal; an unmapped changed target; no change summary; any recommendation below high confidence; an empty recommendation result after complete upstream analysis; or tests left without a production relationship |

An empty result is never `high`. One high-confidence recommendation does not
make a partial or incomplete result `high`.

Identifiers hash repository, revisions, upstream ids, recommendation ids, and
observation ids. They do not include timestamps. Output is sorted by stable ids.
