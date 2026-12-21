"""Fulfilment sees called helper bodies and never credits assumed behaviour."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.callee_bodies import (
    callee_bodies,
    called_names,
    function_definitions,
)
from app.change_intelligence.analysis.fulfilment_judge import (
    _SYSTEM_PROMPT,
    apply_unverified_dependency_consistency,
    relies_on_unverified_code,
    validate_fulfilment_payload,
)
from app.change_intelligence.analysis.hunk_inventory import DiffHunk
from app.change_intelligence.analysis.hunk_scope_verdict import HunkAttribution
from app.change_intelligence.analysis.scope_validation_llm import _assess_hunk_fulfilment
from app.change_intelligence.schemas.semantic_scope import SemanticFulfilmentClassification
from app.llm.service import LLMService
from tests.unit.change_intelligence.test_fulfilment_consistency_and_counters import (
    _REQ1,
    _ScriptedModel,
    _result,
)

_CALL = "+    for item in pending_items(store):"
_HELPER = (
    "def pending_items(store):\n"
    "    return [item for item in store.items if item.open]\n"
)
_SOURCES = {
    "src/store.py": _HELPER + "\n\ndef unrelated():\n    return 1\n",
    "src/worker.py": "class Worker:\n    def process(self, item):\n        return item\n",
    "tests/test_store.py": "def pending_items():\n    return []\n",
}


def _hunk() -> DiffHunk:
    return DiffHunk(
        hunk_id="src/service.py#1",
        path="src/service.py",
        header="@@ -1,2 +1,4 @@",
        old_start=1,
        new_start=1,
        added_lines=(_CALL, "+        Worker().process(item)"),
        removed_lines=(),
        changed_lines=(_CALL, "+        Worker().process(item)"),
        enclosing_symbol="run",
        symbol_limitation=None,
        path_kind="source",
        head_source=(
            "from src.store import pending_items\n\n"
            "def run(store):\n"
            "    for item in pending_items(store):\n"
            "        Worker().process(item)\n"
        ),
    )


def _attribution() -> HunkAttribution:
    return HunkAttribution(
        hunk_id="src/service.py#1",
        path="src/service.py",
        role="implements",
        serves_criteria=(_REQ1,),
        what_it_does="Processes pending items.",
        evidence_lines=(_CALL,),
        path_kind="source",
        enclosing_symbol="run",
    )


def test_called_names_skip_builtins_and_functions_defined_in_the_hunk() -> None:
    lines = [
        "+def helper(x):",
        "+    return len(helper(x)) + compute(x)  # call(ignored)",
        "-    removed_call(x)",
        "+    obj.method(x)",
    ]
    assert called_names(lines) == ["compute", "method"]


def test_callee_bodies_include_repository_helpers_only() -> None:
    payload = {
        "changed_lines": list(_hunk().changed_lines),
        "enclosing_symbol": "run",
    }
    bodies = callee_bodies([payload], _SOURCES)
    assert [(item["path"], item["function"]) for item in bodies] == [
        ("src/store.py", "pending_items"),
        ("src/worker.py", "Worker.process"),
    ]
    assert bodies[0]["head_body"] == _HELPER.rstrip("\n")
    assert bodies[0]["truncated"] is False


def test_callee_bodies_respect_the_budget() -> None:
    payload = {"changed_lines": list(_hunk().changed_lines), "enclosing_symbol": "run"}
    index = function_definitions(_SOURCES)
    assert callee_bodies([payload], _SOURCES, index=index, max_chars=10) == []
    cut = callee_bodies([payload], _SOURCES, index=index, max_body_chars=20)
    assert all(item["truncated"] for item in cut)
    assert all(len(item["head_body"]) == 20 for item in cut)


@pytest.mark.asyncio
async def test_fulfilment_input_includes_called_function_bodies() -> None:
    model = _ScriptedModel({_REQ1: {"label": "delivered_by_pr"}})
    result = _result([_REQ1], (_REQ1,))
    spine = result.evidence_spine.model_copy(update={"head_sources": dict(_SOURCES)})
    result = result.model_copy(update={"evidence_spine": spine})
    await _assess_hunk_fulfilment(
        result,
        {"hunks": [_hunk()], "attributions": [_attribution()]},
        LLMService(model),
    )
    called = model.criteria_sent[0]["called_functions"]
    assert {item["function"] for item in called} == {"pending_items", "Worker.process"}
    assert "item.open" in called[0]["head_body"]


def test_prompt_forbids_assuming_unshown_behaviour() -> None:
    assert "Do not assume behaviour of code you were not shown." in _SYSTEM_PROMPT
    assert (
        "If the criterion depends on code not provided, say so in missing_behaviour"
        in _SYSTEM_PROMPT
    )


@pytest.mark.parametrize(
    ("rationale", "notes", "unverified", "fires"),
    [
        ("Done.", [], ["pending_items filtering"], True),
        ("This assumes the helper excludes closed items.", [], [], True),
        ("Done.", ["The called function body was not shown."], [], True),
        ("Escalates when no response is provided.", [], [], False),
        ("The case is assumed by the criterion text.", [], [], False),
        ("Done.", ["not covered by a test"], [], False),
        (
            "Done.",
            ["The code relies on the helper to skip handled items; this is implied by the tests."],
            [],
            True,
        ),
        ("Done.", ["Both values are likely mapped to one constant in code."], [], True),
        ("The value is likely to change later.", [], [], False),
    ],
)
def test_unverified_reliance_detection(rationale, notes, unverified, fires) -> None:
    assert bool(relies_on_unverified_code(rationale, notes, unverified)) is fires


def test_dependency_veto_lowers_delivered_only() -> None:
    holding = [{"case": "a", "holds_after_pr": True}]
    label, _, change = apply_unverified_dependency_consistency(
        "delivered_by_pr",
        "Done.",
        notes=[],
        unverified_dependencies=["helper"],
        cases=holding,
        has_own_implementation=True,
    )
    assert (label, change["to_label"]) == ("partially_delivered", "partially_delivered")
    assert "helper" in change["reason"]
    label, _, _ = apply_unverified_dependency_consistency(
        "delivered_by_pr",
        "Done.",
        notes=[],
        unverified_dependencies=["helper"],
        cases=holding,
        has_own_implementation=False,
    )
    assert label == "unproven"
    for other in ("partially_delivered", "not_delivered", "already_on_base", "unproven"):
        assert apply_unverified_dependency_consistency(
            other,
            "Done.",
            notes=[],
            unverified_dependencies=["helper"],
            has_own_implementation=True,
        )[2] is None


def _veto(cases: list[dict], *, own: bool, shown: frozenset[str] = frozenset()) -> str:
    return apply_unverified_dependency_consistency(
        "delivered_by_pr",
        "Done.",
        notes=[],
        unverified_dependencies=["pending_items"],
        cases=cases,
        has_own_implementation=own,
        shown_functions=shown,
    )[0]


def test_case_resting_on_an_unverified_call_does_not_hold() -> None:
    via_call = {
        "case": "handled item",
        "holds_after_pr": True,
        "evidence_line": "+    targets = [i for i in pending_items(store) if i.open]",
    }
    direct = {"case": "other", "holds_after_pr": True, "evidence_line": "+    if i.open:"}
    assert _veto([via_call], own=True, shown=frozenset({"pending_items"})) == "not_delivered"
    assert _veto([via_call], own=True) == "unproven"
    assert _veto([via_call, direct], own=True, shown=frozenset({"pending_items"})) == (
        "partially_delivered"
    )


@pytest.mark.asyncio
async def test_delivered_on_unverified_dependency_is_partial_and_traced() -> None:
    model = _ScriptedModel(
        {_REQ1: {"label": "delivered_by_pr", "unverified_dependencies": ["store lookup"]}}
    )
    result = await _assess_hunk_fulfilment(
        _result([_REQ1], (_REQ1,)),
        {"hunks": [_hunk()], "attributions": [_attribution()]},
        LLMService(model),
    )
    item = result.semantic_scope.requirements[0]
    assert item.classification == SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
    assert any("store lookup" in entry for entry in item.missing_functionality)
    components = [row.component for row in item.assessment_trace.overrides]
    assert "fulfilment_dependency_consistency" in components


def test_payload_keeps_unverified_dependencies() -> None:
    rows, error = validate_fulfilment_payload(
        {
            "criteria": [
                {
                    "requirement_id": _REQ1,
                    "label": "delivered_by_pr",
                    "rationale": "Done.",
                    "unverified_dependencies": ["", "helper"],
                }
            ]
        },
        {_REQ1},
    )
    assert error is None
    assert rows[_REQ1]["unverified_dependencies"] == ["helper"]
