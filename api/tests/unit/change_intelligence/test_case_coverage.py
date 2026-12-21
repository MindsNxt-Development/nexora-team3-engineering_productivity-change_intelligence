"""Every case a criterion names must be covered with a supplied evidence line."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.fulfilment_judge import (
    _RESPONSE_SCHEMA,
    _SYSTEM_PROMPT,
    _cases,
    apply_case_coverage,
    evidence_line_supplied,
    supplied_evidence_text,
)
from app.change_intelligence.analysis.scope_validation_llm import _assess_hunk_fulfilment
from app.change_intelligence.schemas.semantic_scope import SemanticFulfilmentClassification
from app.llm.service import LLMService
from tests.unit.change_intelligence.test_fulfilment_consistency_and_counters import (
    _LINE,
    _REQ1,
    _ScriptedModel,
    _attribution,
    _hunk,
    _result,
)


def _case(name: str, covered: bool, line: str | None) -> dict:
    row = {"case": name, "required_outcome": "", "outcome_after_pr": "", "covered": covered}
    if line is not None:
        row["evidence_line"] = line
    return row


def test_schema_asks_for_coverage_and_an_evidence_line_per_case() -> None:
    case_schema = _RESPONSE_SCHEMA["json_schema"]["schema"]["properties"]["criteria"][
        "items"
    ]["properties"]["cases"]["items"]
    assert {"covered", "evidence_line"} <= set(case_schema["required"])
    assert "every listed value" in _SYSTEM_PROMPT


def test_cases_accept_covered_and_legacy_holds_after_pr() -> None:
    rows = _cases(
        [
            _case("a", True, "x = 1"),
            {"case": "b", "holds_after_pr": False},
            {"case": "c"},
        ]
    )
    assert [(row["case"], row["holds_after_pr"]) for row in rows] == [("a", True), ("b", False)]
    assert rows[0]["evidence_line"] == "x = 1"
    assert "evidence_line" not in rows[1]


def test_evidence_line_must_come_from_supplied_code() -> None:
    supplied = supplied_evidence_text(
        {
            "implementation_hunks": [{"changed_lines": [_LINE]}],
            "called_functions": [{"head_body": "def helper():\n    return 1"}],
        }
    )
    assert evidence_line_supplied("if item.state in ACTIVE_STATES:", supplied)
    assert evidence_line_supplied("+    if   item.state in ACTIVE_STATES:", supplied)
    assert evidence_line_supplied("return 1", supplied)
    assert evidence_line_supplied("+def helper():\n+    return 1", supplied)
    assert not evidence_line_supplied("+def helper():\n+    return 2", supplied)
    assert not evidence_line_supplied("if item.state == OTHER:", supplied)
    assert not evidence_line_supplied("", supplied)


def test_merged_or_elided_quotes_count_when_each_fragment_starts_with_supplied_code() -> None:
    supplied = supplied_evidence_text(
        {
            "test_hunks": [
                {
                    "changed_lines": [
                        "+def test_closed_items_do_not_block(store):",
                        "+    with pytest.raises(InvalidRequestError, match='overlap'):",
                        "+        submit(store, first_day, last_day)",
                        "+    assert replacement.status is RequestStatus.PENDING",
                    ]
                }
            ]
        }
    )
    merged = (
        "with pytest.raises(InvalidRequestError, match='overlap'): "
        "submit(store, first_day, last_day)"
    )
    elided = (
        "def test_closed_items_do_not_block(...): ... "
        "assert replacement.status is RequestStatus.PENDING"
    )
    assert evidence_line_supplied(merged, supplied)
    assert evidence_line_supplied(
        "+    with pytest.raises(InvalidRequestError, match='overlap'):,"
        "+        submit(store, first_day, last_day)",
        supplied,
    )
    assert evidence_line_supplied(elided, supplied)
    assert not evidence_line_supplied(
        "assert replacement.status is RequestStatus.APPROVED", supplied
    )
    assert not evidence_line_supplied(
        "with pytest.raises(InvalidRequestError, match='overlap'): submit(other)", supplied
    )


@pytest.mark.parametrize(
    ("cases", "expected", "uncovered"),
    [
        ([_case("first", True, _LINE)], "delivered_by_pr", []),
        ([_case("first", True, _LINE), _case("second", True, "")], "partially_delivered", ["second"]),
        (
            [_case("first", True, _LINE), _case("second", True, "+    invented()")],
            "partially_delivered",
            ["second"],
        ),
        ([_case("first", True, None)], "delivered_by_pr", []),
    ],
)
def test_case_coverage_veto(cases, expected, uncovered) -> None:
    supplied = supplied_evidence_text({"implementation_hunks": [{"changed_lines": [_LINE]}]})
    label, _, change, missing = apply_case_coverage(
        "delivered_by_pr", "Done.", _cases(cases), supplied
    )
    assert label == expected
    assert missing == uncovered
    assert (change is None) is (expected == "delivered_by_pr")


def _sibling(name: str, line: str, outcome: str = "Item is handled") -> dict:
    return {**_case(name, True, line), "required_outcome": outcome}


def test_evidence_naming_only_a_sibling_value_does_not_cover_the_case() -> None:
    line = "+        lambda item: item.level is Level.SECOND"
    supplied = supplied_evidence_text({"implementation_hunks": [{"changed_lines": [line]}]})
    cases = _cases(
        [
            _sibling("First level item reaches its limit", line),
            _sibling("Second level item reaches its limit", line),
            _sibling("Other level item reaches its limit", line, "Item is not handled"),
        ]
    )
    label, _, change, missing = apply_case_coverage("delivered_by_pr", "Done.", cases, supplied)
    assert label == "partially_delivered"
    assert missing == ["First level item reaches its limit"]
    assert change is not None


def test_evidence_naming_both_sibling_values_covers_both() -> None:
    line = "+ALLOWED = (Level.FIRST, Level.SECOND)"
    supplied = supplied_evidence_text({"implementation_hunks": [{"changed_lines": [line]}]})
    cases = _cases(
        [
            _sibling("First level item reaches its limit", line),
            _sibling("Second level item reaches its limit", line),
        ]
    )
    assert apply_case_coverage("delivered_by_pr", "Done.", cases, supplied)[0] == "delivered_by_pr"


def test_prompt_rejects_test_only_and_vacuous_credit() -> None:
    assert "prevents nothing" in _SYSTEM_PROMPT
    assert "not that the code produces it" in _SYSTEM_PROMPT
    assert "does not exist at all, use not_delivered" in _SYSTEM_PROMPT.replace("\n", " ")


def test_case_coverage_never_raises_a_label() -> None:
    cases = _cases([_case("first", True, _LINE)])
    for label in ("partially_delivered", "not_delivered", "already_on_base", "unproven"):
        assert apply_case_coverage(label, "x", cases, _LINE)[0] == label


@pytest.mark.asyncio
async def test_uncovered_listed_case_makes_delivery_partial_and_is_missing() -> None:
    model = _ScriptedModel(
        {
            _REQ1: {
                "label": "delivered_by_pr",
                "cases": [
                    _case("first listed value", True, _LINE),
                    _case("second listed value", True, ""),
                ],
            }
        }
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    item = result.semantic_scope.requirements[0]
    assert item.classification == SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
    assert "second listed value" in item.missing_functionality
    components = [row.component for row in item.assessment_trace.overrides]
    assert "fulfilment_case_coverage" in components


@pytest.mark.asyncio
async def test_evidence_from_another_criterions_hunk_in_the_same_call_counts() -> None:
    other = "req:ac:example:2"
    model = _ScriptedModel(
        {
            _REQ1: {
                "label": "delivered_by_pr",
                "cases": [_case("only case", True, _LINE)],
            },
            other: {
                "label": "delivered_by_pr",
                "cases": [_case("shared condition", True, _LINE)],
            },
        }
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1, other], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    judged = {item.requirement_id: item for item in result.semantic_scope.requirements}
    components = [row.component for row in judged[other].assessment_trace.overrides]
    assert "fulfilment_case_coverage" not in components


@pytest.mark.asyncio
async def test_case_reported_not_covered_is_listed_as_missing() -> None:
    model = _ScriptedModel(
        {
            _REQ1: {
                "label": "delivered_by_pr",
                "missing_behaviour": ["some other gap"],
                "cases": [
                    _case("first listed value", True, _LINE),
                    _case("second listed value", False, ""),
                ],
            }
        }
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution((_REQ1,))]},
        LLMService(model),
    )
    item = result.semantic_scope.requirements[0]
    assert item.classification == SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
    assert item.missing_functionality == ["some other gap", "second listed value"]
