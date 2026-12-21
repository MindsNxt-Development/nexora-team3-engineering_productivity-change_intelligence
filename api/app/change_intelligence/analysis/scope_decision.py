"""Pure scope and fulfilment roll-ups for the published ScopeDecisionRecord.

``scope_rollup`` answers whether this PR's own changes served the task.
``fulfilment_rollup`` reports whether each criterion is satisfied in the
codebase. Fulfilment never feeds ``scope_verdict``.
"""

from __future__ import annotations

from app.change_intelligence.schemas.semantic_scope import (
    OverallSemanticScopeClassification,
    RequirementSemanticAssessment,
    ScopeAssessmentOverride,
    ScopeDecisionRecord,
    SemanticFulfilmentClassification,
)

_CONTRIBUTION = {
    SemanticFulfilmentClassification.IMPLEMENTS,
    SemanticFulfilmentClassification.MODIFIED,
    SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
}
_UNPROVEN = {
    SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
    SemanticFulfilmentClassification.AMBIGUOUS,
    SemanticFulfilmentClassification.NEEDS_REVIEW,
}

_VERDICT_TO_OVERALL = {
    "in_scope": OverallSemanticScopeClassification.FULLY_ADDRESSED,
    "partially_in_scope": OverallSemanticScopeClassification.PARTIALLY_ADDRESSED,
    "out_of_scope": OverallSemanticScopeClassification.UNSUPPORTED,
    "insufficient_evidence": OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE,
}


def _authoritative(
    assessments: list[RequirementSemanticAssessment],
) -> list[RequirementSemanticAssessment]:
    """Explicit acceptance criteria, else inferred requirements, else all rows.

    Same precedence as the judged and displayed criteria, so a task that also
    carries inferred requirements never counts them alongside its criteria.
    """
    def kind(item: RequirementSemanticAssessment) -> str:
        return (item.source_kind or "").strip().lower()

    criteria = [item for item in assessments if kind(item) == "acceptance_criterion"]
    if criteria:
        return criteria
    inferred = [item for item in assessments if kind(item) in {"inferred_from_task", ""}]
    return inferred or list(assessments)


_NEGATIVE = {
    SemanticFulfilmentClassification.UNRELATED,
    SemanticFulfilmentClassification.NOT_IMPLEMENTED,
}
_AREA = _CONTRIBUTION | {SemanticFulfilmentClassification.CONTRADICTS}


def scope_rollup(
    assessments: list[RequirementSemanticAssessment],
    *,
    evidence_inspected: bool,
    all_changed_paths_inspected: bool | None = None,
    unrelated_changed_path: bool = False,
) -> str:
    """Roll requirement labels into the PR scope verdict.

    Truth table (contribution = implements / modified / partially_implements;
    contradicts is task-area engagement, not a positive contribution by itself
    and never forces out_of_scope):

    | labels | paths inspected | unrelated changed path | verdict |
    | all insufficient_evidence | any | any | insufficient_evidence |
    | some contribution | yes | no | in_scope |
    | some contribution | yes | yes | partially_in_scope |
    | some contradicts, no unrelated | yes | no | in_scope |
    | all unrelated or not_implemented | yes | any | out_of_scope |
    | any insufficient, no contribution, not every path inspected | no | any | insufficient_evidence |
    | any insufficient, no contribution, every path inspected | yes | any | insufficient_evidence |
    """
    inspected = (
        evidence_inspected
        if all_changed_paths_inspected is None
        else all_changed_paths_inspected
    )
    rows = _authoritative(assessments)
    if not rows:
        return "insufficient_evidence"
    if all(item.classification in _UNPROVEN for item in rows):
        return "insufficient_evidence"
    contributes = any(item.classification in _AREA for item in rows)
    unrelated = unrelated_changed_path or any(
        item.classification == SemanticFulfilmentClassification.UNRELATED
        for item in rows
    )
    if contributes and unrelated:
        return "partially_in_scope"
    if contributes:
        return "in_scope"
    if any(item.classification in _UNPROVEN for item in rows):
        return "insufficient_evidence"
    if not inspected:
        return "insufficient_evidence"
    if all(
        item.classification in _NEGATIVE
        or item.classification == SemanticFulfilmentClassification.RELATED_SUPPORTING
        for item in rows
    ):
        return "out_of_scope"
    return "out_of_scope"


def fulfilment_status(classification: SemanticFulfilmentClassification) -> str:
    if classification in {
        SemanticFulfilmentClassification.IMPLEMENTS,
        SemanticFulfilmentClassification.MODIFIED,
    }:
        return "delivered_by_pr"
    if classification == SemanticFulfilmentClassification.RELATED_SUPPORTING:
        return "already_on_base"
    if classification == SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS:
        return "partially_delivered"
    if classification in {
        SemanticFulfilmentClassification.NOT_IMPLEMENTED,
        SemanticFulfilmentClassification.UNRELATED,
        SemanticFulfilmentClassification.CONTRADICTS,
    }:
        return "not_delivered"
    if classification == SemanticFulfilmentClassification.NEEDS_REVIEW:
        return "needs_review"
    return "unproven"


def fulfilment_rollup(
    assessments: list[RequirementSemanticAssessment],
) -> dict[str, str]:
    return {
        item.requirement_id: fulfilment_status(item.classification)
        for item in _authoritative(assessments)
    }


NO_CRITERION_DELIVERED_NOTE = (
    "Changes touch task-related code but deliver no acceptance criterion"
)


def apply_scope_fulfilment_consistency(
    scope_verdict: str,
    fulfilment_summary: dict[str, str],
) -> tuple[str, dict[str, str] | None]:
    """Veto only: an in/partially-in-scope verdict needs a criterion the PR delivers.

    When every criterion has a decided label and none is delivered_by_pr or
    partially_delivered, the verdict becomes out_of_scope. Undecided
    (unproven, needs_review) criteria leave the verdict alone.
    """
    if scope_verdict not in {"in_scope", "partially_in_scope"} or not fulfilment_summary:
        return scope_verdict, None
    labels = set(fulfilment_summary.values())
    if labels & {"unproven", "needs_review"} or labels & {"delivered_by_pr", "partially_delivered"}:
        return scope_verdict, None
    return (
        "out_of_scope",
        {
            "from_label": scope_verdict,
            "to_label": "out_of_scope",
            "reason": NO_CRITERION_DELIVERED_NOTE,
        },
    )


def fulfilment_counters(fulfilment_summary: dict[str, str]) -> dict[str, int]:
    """Every published criterion counter, derived only from ``fulfilment_summary``.

    Independent of the scope verdict, so in / partially / out of scope PRs
    count criteria the same way. Each criterion lands in exactly one bucket
    (an unknown label counts as unproven), so the buckets sum to ``total``.
    """
    buckets = {
        "implemented_in_pr": 0,
        "partially": 0,
        "already_implemented": 0,
        "not_completed": 0,
        "unproven": 0,
        "needs_review": 0,
    }
    for label in fulfilment_summary.values():
        buckets[_COUNTER_BUCKET.get(label, "unproven")] += 1
    total = len(fulfilment_summary)
    if sum(buckets.values()) != total:
        raise AssertionError(
            f"fulfilment counters {buckets} do not sum to {total} criteria"
        )
    return {
        "total": total,
        "satisfied": buckets["implemented_in_pr"] + buckets["already_implemented"],
        **buckets,
    }


_COUNTER_BUCKET = {
    "delivered_by_pr": "implemented_in_pr",
    "partially_delivered": "partially",
    "already_on_base": "already_implemented",
    "not_delivered": "not_completed",
    "unproven": "unproven",
    "needs_review": "needs_review",
}


def decision_confidence(
    assessments: list[RequirementSemanticAssessment],
    *,
    evidence_complete: bool,
    llm_failed: bool,
    changed_content_complete: bool | None = None,
    context_omitted: bool = False,
) -> str:
    """Confidence for the published scope decision.

    - high: every changed hunk and the full body of every changed function
      was judged, and every authoritative label came from an accepted LLM reply.
    - medium: decisive changed content was judged, but some neighbour or
      baseline context was omitted.
    - low: changed content was omitted, the judge failed, or any label came
      from a deterministic fallback.
    """
    rows = _authoritative(assessments)
    accepted = bool(rows) and all(
        item.assessment_method in {"llm", "llm_coerced"} for item in rows
    )
    changed_ok = (
        evidence_complete if changed_content_complete is None else changed_content_complete
    )
    if llm_failed or not changed_ok or not accepted:
        return "low"
    if context_omitted or not evidence_complete:
        return "medium"
    return "high"


def build_scope_decision(
    assessments: list[RequirementSemanticAssessment],
    *,
    evidence_inspected: bool,
    evidence_complete: bool,
    llm_failed: bool = False,
    limitations: list[str] | None = None,
    all_changed_paths_inspected: bool | None = None,
    unrelated_changed_path: bool = False,
    changed_content_complete: bool | None = None,
    context_omitted: bool = False,
) -> ScopeDecisionRecord:
    verdict = (
        "insufficient_evidence"
        if llm_failed
        else scope_rollup(
            assessments,
            evidence_inspected=evidence_inspected,
            all_changed_paths_inspected=all_changed_paths_inspected,
            unrelated_changed_path=unrelated_changed_path,
        )
    )
    overrides: list[ScopeAssessmentOverride] = []
    notes = list(limitations or [])
    for item in assessments:
        if item.assessment_trace is not None:
            overrides.extend(item.assessment_trace.overrides)
        if item.classification == SemanticFulfilmentClassification.CONTRADICTS:
            note = f"Change contradicts acceptance criterion {item.requirement_id}"
            if note not in notes:
                notes.append(note)
    return ScopeDecisionRecord(
        scope_verdict=verdict,  # type: ignore[arg-type]
        fulfilment_summary=fulfilment_rollup(assessments),
        confidence=decision_confidence(  # type: ignore[arg-type]
            assessments,
            evidence_complete=evidence_complete and not llm_failed,
            llm_failed=llm_failed,
            changed_content_complete=changed_content_complete,
            context_omitted=context_omitted,
        ),
        overrides=overrides,
        limitations=notes,
    )


def overall_from_verdict(verdict: str | None) -> OverallSemanticScopeClassification:
    if not verdict:
        return OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    return _VERDICT_TO_OVERALL.get(
        verdict, OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )


def missing_tests_limitation(
    *,
    scope_verdict: str | None,
    changed_paths: list[str],
) -> str | None:
    if scope_verdict not in {"in_scope", "partially_in_scope"}:
        return None
    paths = [path.replace("\\", "/") for path in changed_paths if path]
    if not paths:
        return None
    production = [
        path
        for path in paths
        if not (
            path.startswith("tests/")
            or "/tests/" in path
            or path.startswith("test_")
            or path.endswith("_test.py")
        )
    ]
    tests = [path for path in paths if path not in production]
    if production and not tests:
        return "No tests added for in-scope changes"
    return None
