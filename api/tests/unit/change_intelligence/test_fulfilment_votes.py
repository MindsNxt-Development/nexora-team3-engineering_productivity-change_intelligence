"""Fulfilment judge voting: two runs, a third on disagreement, needs_review without a majority."""

from __future__ import annotations

import json

import pytest

from app.change_intelligence.analysis.scope_decision import (
    apply_scope_fulfilment_consistency,
    fulfilment_counters,
    fulfilment_rollup,
)
from app.change_intelligence.analysis.scope_judge_settings import load_scope_judge_settings
from app.change_intelligence.analysis.scope_validation_llm import (
    _assess_hunk_fulfilment,
    _publish_hunk_scope_decision,
)
from app.change_intelligence.schemas.semantic_scope import SemanticFulfilmentClassification
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService
from tests.unit.change_intelligence.test_fulfilment_consistency_and_counters import (
    _LINE,
    _REQ1,
    _REQ2,
    _attribution,
    _hunk,
    _result,
)

_CASE = {"case": "only case", "required_outcome": "", "outcome_after_pr": "", "evidence_line": _LINE}
_REPLIES = {
    "delivered_by_pr": {"label": "delivered_by_pr", "cases": [{**_CASE, "covered": True}]},
    "partially_delivered": {
        "label": "partially_delivered",
        "missing_behaviour": ["one listed value"],
        "cases": [{**_CASE, "covered": True}],
    },
    "not_delivered": {
        "label": "not_delivered",
        "missing_behaviour": ["everything"],
        "cases": [{**_CASE, "covered": False}],
    },
}


class _RunScriptedModel:
    """Answers judge run ``n`` with ``runs[n]`` (requirement id -> label)."""

    model = "test-model"
    provider_name = "test"

    def __init__(self, runs: list[dict[str, str]]) -> None:
        self.runs = runs
        self.calls = 0

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        user = next(item.content for item in request.messages if item.role == "user")
        criteria = json.loads(user)["criteria"]
        if self.calls >= len(self.runs):
            raise AssertionError("unexpected extra fulfilment run")
        labels = self.runs[self.calls]
        self.calls += 1
        rows = [
            {
                "requirement_id": item["requirement_id"],
                "rationale": f"Judged {labels[item['requirement_id']]}.",
                "missing_behaviour": [],
                "notes": [],
                "baseline_lines": [],
                **_REPLIES[labels[item["requirement_id"]]],
            }
            for item in criteria
        ]
        return LLMCompletion(content=json.dumps({"criteria": rows}), model=self.model)

    def connection_report(self, **kwargs):
        raise AssertionError("unused")


async def _judge(runs: list[dict[str, str]], requirement_ids=(_REQ1,)):
    model = _RunScriptedModel(runs)
    attribution = {"hunks": [_hunk()], "attributions": [_attribution(tuple(requirement_ids))]}
    result = await _assess_hunk_fulfilment(
        _result(list(requirement_ids), tuple(requirement_ids)),
        attribution,
        LLMService(model),
    )
    judged = {item.requirement_id: item for item in result.semantic_scope.requirements}
    return model, judged, result, attribution


def test_fulfilment_votes_default_to_two_and_are_capped_at_three(monkeypatch) -> None:
    monkeypatch.delenv("FULFILMENT_VOTES", raising=False)
    assert load_scope_judge_settings().fulfilment_votes == 2
    monkeypatch.setenv("FULFILMENT_VOTES", "3")
    assert load_scope_judge_settings().fulfilment_votes == 3


@pytest.mark.asyncio
async def test_two_agreeing_runs_need_no_third(monkeypatch) -> None:
    monkeypatch.setenv("FULFILMENT_VOTES", "2")
    model, judged, _, _ = await _judge([{_REQ1: "delivered_by_pr"}] * 2)
    assert model.calls == 2
    item = judged[_REQ1]
    assert item.classification == SemanticFulfilmentClassification.IMPLEMENTS
    assert item.assessment_trace.fulfilment_votes == ["delivered_by_pr", "delivered_by_pr"]


@pytest.mark.asyncio
async def test_disagreement_runs_a_third_and_takes_the_majority(monkeypatch) -> None:
    monkeypatch.setenv("FULFILMENT_VOTES", "2")
    model, judged, _, _ = await _judge(
        [
            {_REQ1: "delivered_by_pr", _REQ2: "delivered_by_pr"},
            {_REQ1: "not_delivered", _REQ2: "delivered_by_pr"},
            {_REQ1: "not_delivered", _REQ2: "delivered_by_pr"},
        ],
        requirement_ids=(_REQ1, _REQ2),
    )
    assert model.calls == 3
    assert judged[_REQ1].classification == SemanticFulfilmentClassification.NOT_IMPLEMENTED
    assert judged[_REQ1].assessment_trace.fulfilment_votes == [
        "delivered_by_pr",
        "not_delivered",
        "not_delivered",
    ]
    assert judged[_REQ2].classification == SemanticFulfilmentClassification.IMPLEMENTS


@pytest.mark.asyncio
async def test_no_majority_is_needs_review_and_not_counted_as_delivered(monkeypatch) -> None:
    monkeypatch.setenv("FULFILMENT_VOTES", "2")
    model, judged, result, attribution = await _judge(
        [
            {_REQ1: "delivered_by_pr"},
            {_REQ1: "partially_delivered"},
            {_REQ1: "not_delivered"},
        ]
    )
    assert model.calls == 3
    item = judged[_REQ1]
    assert item.classification == SemanticFulfilmentClassification.NEEDS_REVIEW
    assert item.explanation.startswith("Needs review: judges disagreed")
    assert item.evidence == []
    assert item.assessment_trace.fulfilment_votes == [
        "delivered_by_pr",
        "partially_delivered",
        "not_delivered",
    ]
    assert [row.component for row in item.assessment_trace.overrides][-1] == "fulfilment_votes"

    summary = fulfilment_rollup(list(result.semantic_scope.requirements))
    assert summary == {_REQ1: "needs_review"}
    counters = fulfilment_counters(summary)
    assert counters["needs_review"] == 1
    assert counters["implemented_in_pr"] == 0 and counters["satisfied"] == 0
    assert apply_scope_fulfilment_consistency("in_scope", summary) == ("in_scope", None)

    published = _publish_hunk_scope_decision(result, attribution).semantic_scope.scope_decision
    assert published.confidence == "medium"
    assert any(note.startswith("Needs review: judges disagreed") for note in published.limitations)


@pytest.mark.asyncio
async def test_three_votes_start_together_and_two_of_three_win(monkeypatch) -> None:
    monkeypatch.setenv("FULFILMENT_VOTES", "3")
    model, judged, _, _ = await _judge(
        [{_REQ1: "delivered_by_pr"}, {_REQ1: "partially_delivered"}, {_REQ1: "delivered_by_pr"}]
    )
    assert model.calls == 3
    assert judged[_REQ1].classification == SemanticFulfilmentClassification.IMPLEMENTS


@pytest.mark.asyncio
async def test_one_vote_runs_the_judge_once(monkeypatch) -> None:
    monkeypatch.setenv("FULFILMENT_VOTES", "1")
    model, judged, _, _ = await _judge([{_REQ1: "partially_delivered"}])
    assert model.calls == 1
    assert judged[_REQ1].classification == SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
