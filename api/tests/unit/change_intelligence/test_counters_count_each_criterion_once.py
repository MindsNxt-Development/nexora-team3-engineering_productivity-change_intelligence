"""Each acceptance criterion is counted exactly once."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.scope_decision import (
    build_scope_decision,
    fulfilment_counters,
    fulfilment_rollup,
)
from app.change_intelligence.schemas.semantic_scope import (
    EvidenceCertainty,
    RequirementSemanticAssessment,
    SemanticFulfilmentClassification,
)

_C = SemanticFulfilmentClassification
_BUCKETS = ("implemented_in_pr", "partially", "already_implemented", "not_completed", "unproven")


def _row(requirement_id: str, classification, source_kind: str) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id=requirement_id,
        statement=f"Requirement {requirement_id}",
        source_kind=source_kind,
        classification=classification,
        certainty=EvidenceCertainty.MEDIUM,
        explanation="fixture",
        assessment_method="llm",
    )


def test_inferred_requirements_are_not_counted_alongside_criteria() -> None:
    rows = [
        *(_row(f"req:ac:{i}", _C.NOT_IMPLEMENTED, "acceptance_criterion") for i in range(5)),
        *(_row(f"req:inf:{i}", _C.RELATED_SUPPORTING, "inferred_from_task") for i in range(5)),
    ]
    counters = fulfilment_counters(fulfilment_rollup(rows))
    assert counters["total"] == 5
    assert counters["not_completed"] == 5
    assert counters["already_implemented"] == 0
    decision = build_scope_decision(rows, evidence_inspected=True, evidence_complete=True)
    assert set(decision.fulfilment_summary) == {f"req:ac:{i}" for i in range(5)}


def test_inferred_requirements_count_when_there_are_no_criteria() -> None:
    rows = [_row(f"req:inf:{i}", _C.IMPLEMENTS, "inferred_from_task") for i in range(3)]
    assert fulfilment_counters(fulfilment_rollup(rows))["implemented_in_pr"] == 3


@pytest.mark.parametrize(
    "labels",
    [
        ["delivered_by_pr", "partially_delivered", "already_on_base", "not_delivered", "unproven"],
        ["not_delivered"] * 5,
        ["some_future_label", "delivered_by_pr"],
        [],
    ],
)
def test_counter_buckets_sum_to_the_number_of_criteria(labels) -> None:
    counters = fulfilment_counters({f"req:{i}": label for i, label in enumerate(labels)})
    assert counters["total"] == len(labels)
    assert sum(counters[key] for key in _BUCKETS) == counters["total"]
    assert counters["satisfied"] == counters["implemented_in_pr"] + counters["already_implemented"]
