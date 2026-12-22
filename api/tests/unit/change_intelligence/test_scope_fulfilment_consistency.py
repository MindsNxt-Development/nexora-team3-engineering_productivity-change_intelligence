"""Scope verdict veto: in/partially-in-scope needs a criterion the PR delivers."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.hunk_scope_verdict import HunkAttribution
from app.change_intelligence.analysis.scope_attribution_judge import _SYSTEM_PROMPT
from app.change_intelligence.analysis.scope_decision import (
    NO_CRITERION_DELIVERED_NOTE,
    apply_scope_fulfilment_consistency,
    overall_from_verdict,
)
from app.change_intelligence.analysis.scope_validation_llm import _publish_hunk_scope_decision
from app.change_intelligence.schemas.semantic_scope import SemanticFulfilmentClassification
from tests.unit.change_intelligence.test_fulfilment_consistency_and_counters import (
    _REQ1,
    _REQ2,
    _result,
)


@pytest.mark.parametrize(
    ("verdict", "labels", "expected"),
    [
        ("in_scope", ["not_delivered", "already_on_base"], "out_of_scope"),
        ("partially_in_scope", ["not_delivered", "not_delivered"], "out_of_scope"),
        ("in_scope", ["partially_delivered", "not_delivered"], "in_scope"),
        ("partially_in_scope", ["delivered_by_pr", "not_delivered"], "partially_in_scope"),
        ("in_scope", ["unproven", "not_delivered"], "in_scope"),
        ("out_of_scope", ["delivered_by_pr"], "out_of_scope"),
        ("insufficient_evidence", ["not_delivered"], "insufficient_evidence"),
    ],
)
def test_scope_can_only_be_lowered_when_no_criterion_is_delivered(verdict, labels, expected) -> None:
    summary = {f"req:{index}": label for index, label in enumerate(labels)}
    after, change = apply_scope_fulfilment_consistency(verdict, summary)
    assert after == expected
    assert (change is not None) == (after != verdict)
    if change is not None:
        assert change == {
            "from_label": verdict,
            "to_label": "out_of_scope",
            "reason": NO_CRITERION_DELIVERED_NOTE,
        }


def test_publish_records_the_veto_in_the_trace() -> None:
    result = _result([_REQ1, _REQ2], (_REQ1,))
    semantic = result.semantic_scope
    requirements = [
        item.model_copy(update={"classification": SemanticFulfilmentClassification.NOT_IMPLEMENTED})
        for item in semantic.requirements
    ]
    result = result.model_copy(
        update={"semantic_scope": semantic.model_copy(update={"requirements": requirements})}
    )
    attribution = {
        "attributions": [
            HunkAttribution(
                hunk_id="src/service.py#1",
                path="src/service.py",
                role="supports",
                serves_criteria=(_REQ1,),
                what_it_does="Renames a helper and updates its call site.",
                evidence_lines=("+    return helper(item)",),
                path_kind="source",
            )
        ]
    }
    published = _publish_hunk_scope_decision(result, attribution)
    decision = published.semantic_scope.scope_decision
    assert decision.scope_verdict == "out_of_scope"
    assert published.semantic_scope.overall_classification == overall_from_verdict("out_of_scope")
    assert NO_CRITERION_DELIVERED_NOTE in decision.limitations
    assert [(row.component, row.from_label, row.to_label) for row in decision.overrides] == [
        ("scope_fulfilment_consistency", "in_scope", "out_of_scope")
    ]


def test_attribution_prompt_states_behaviour_preserving_changes_are_not_contribution() -> None:
    assert (
        "A change that only renames, moves, re-imports, reformats or updates call sites "
        "without changing what the code does is not contribution to any criterion; "
        "role = unrelated (or test for test files), even if it touches code the task "
        "depends on."
    ) in _SYSTEM_PROMPT
    assert (
        "A hunk that only reads, reports or displays data produced by the task's "
        "behaviour, without changing that behaviour, does not serve the task's criteria."
    ) in _SYSTEM_PROMPT
