"""Generalisation cases are declared before live execution."""

from tests.unit.change_intelligence.generalisation_scope_harness import (
    CASES,
    generalisation_records,
)


def test_generalisation_cases_are_declared_before_execution() -> None:
    assert set(CASES) == {"g1", "g2", "g3", "g4"}
    assert CASES["g1"]["expected"] == "in_scope"
    assert CASES["g2"]["expected"] == "out_of_scope"
    assert CASES["g3"]["expected"] == "partially_in_scope"
    assert CASES["g4"]["expected"] == "in_scope"
    for case_id in CASES:
        records, case = generalisation_records(case_id)
        assert records.pull_requests[1].body.endswith(case["task_id"])
        assert records.tasks[case["task_id"]].acceptance_criteria
