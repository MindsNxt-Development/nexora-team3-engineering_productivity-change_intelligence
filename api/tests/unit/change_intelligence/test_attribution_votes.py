"""Hunk attribution self-consistency: majority vote per hunk across judge runs."""

from __future__ import annotations

import json
import logging

import pytest

from app.change_intelligence.analysis.hunk_inventory import parse_file_hunks
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    scope_verdict_from_hunks,
)
from app.change_intelligence.analysis.scope_attribution_judge import (
    attribute_hunks,
    majority_attributions,
)
from app.change_intelligence.analysis.scope_judge_settings import ScopeJudgeSettings
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_AC = "req:ac:example:1"
_PATCH = """@@ -1,2 +1,3 @@
 def compute():
+    return 1
     return 0
"""


def _row(hunk_id: str, role: str, serves: tuple[str, ...] = (), *, path: str = "src/a.py"):
    return HunkAttribution(
        hunk_id=hunk_id,
        path=path,
        role=role,
        serves_criteria=serves,
        what_it_does="Changes the value.",
        evidence_lines=(),
        path_kind="test" if path.startswith("tests/") else "source",
    )


def test_majority_wins_and_variation_is_recorded_for_non_test_hunks() -> None:
    runs = [
        [_row("src/a.py#1", "unrelated"), _row("tests/t.py#1", "test", path="tests/t.py")],
        [_row("src/a.py#1", "implements", (_AC,)), _row("tests/t.py#1", "test", (_AC,), path="tests/t.py")],
        [_row("src/a.py#1", "unrelated"), _row("tests/t.py#1", "test", path="tests/t.py")],
    ]
    merged, variations = majority_attributions(runs)
    by_id = {item.hunk_id: item for item in merged}
    assert by_id["src/a.py#1"].role == "unrelated"
    assert by_id["tests/t.py#1"].serves_criteria == ()
    # Test-file hunks never mark the attribution as varied.
    assert [item["hunk_id"] for item in variations] == ["src/a.py#1"]
    assert variations[0]["majority"] is True
    assert variations[0]["votes"][0] == {"role": "unrelated", "serves_criteria": [], "count": 2}


def test_criteria_order_does_not_split_the_vote() -> None:
    runs = [
        [_row("src/a.py#1", "implements", (_AC, "req:ac:example:2"))],
        [_row("src/a.py#1", "implements", ("req:ac:example:2", _AC))],
    ]
    _, variations = majority_attributions(runs)
    assert variations == []


def test_variation_lowers_confidence_and_names_the_hunk() -> None:
    merged = [_row("src/a.py#1", "implements", (_AC,))]
    stable = scope_verdict_from_hunks(merged)
    assert stable.confidence == "high"

    majority = [{"hunk_id": "src/a.py#1", "majority": True, "votes": []}]
    varied = scope_verdict_from_hunks(merged, variations=majority)
    assert varied.scope_verdict == "in_scope"
    assert varied.confidence == "medium"
    assert "Hunk attribution varied across runs — needs review: src/a.py#1" in varied.limitations

    split = [{"hunk_id": "src/a.py#1", "majority": False, "votes": []}]
    assert scope_verdict_from_hunks(merged, variations=split).confidence == "low"


def _split(hunk_id: str, *votes: tuple[str, tuple[str, ...]]) -> list[dict]:
    return [
        {
            "hunk_id": hunk_id,
            "majority": False,
            "votes": [{"role": role, "serves_criteria": list(serves), "count": 1} for role, serves in votes],
        }
    ]


def test_split_vote_that_cannot_change_the_verdict_is_medium() -> None:
    merged = [
        _row("src/a.py#1", "implements", (_AC,)),
        _row("src/b.py#1", "unrelated", ()),
        _row("src/c.py#1", "unrelated", ()),
    ]
    split = _split("src/c.py#1", ("unrelated", ()), ("implements", (_AC,)), ("supports", ()))
    verdict = scope_verdict_from_hunks(merged, variations=split)
    assert verdict.scope_verdict == "partially_in_scope"
    assert verdict.confidence == "medium"
    assert "needs review: src/c.py#1" in verdict.limitations[-1]


def test_split_vote_that_can_change_the_verdict_is_low() -> None:
    merged = [_row("src/a.py#1", "implements", (_AC,)), _row("src/b.py#1", "unrelated", ())]
    split = _split("src/b.py#1", ("unrelated", ()), ("supports", (_AC,)))
    verdict = scope_verdict_from_hunks(merged, variations=split)
    assert verdict.scope_verdict == "partially_in_scope"
    assert verdict.confidence == "low"


class _AlternatingJudge:
    model = "gpt-4.1"
    provider_name = "test"

    def __init__(self, roles: list[str], evidence: list[str] | None = None) -> None:
        self.roles = roles
        self.evidence = evidence or ["+    return 1"]
        self.calls = 0

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        role = self.roles[self.calls % len(self.roles)]
        line = self.evidence[self.calls % len(self.evidence)]
        self.calls += 1
        reply = {
            "hunks": [
                {
                    "hunk_id": "src/service.py#1",
                    "role": role,
                    "serves_criteria": [_AC] if role == "implements" else [],
                    "what_it_does": "Returns one.",
                    "evidence_lines": [line],
                }
            ]
        }
        return LLMCompletion(content=json.dumps(reply), model=self.model)

    def connection_report(self, **kwargs):
        raise AssertionError("unused")


def _settings(votes: int) -> ScopeJudgeSettings:
    return ScopeJudgeSettings(
        model="gpt-4.1",
        fallback_model="",
        temperature=0.0,
        max_tokens=1000,
        timeout_seconds=5.0,
        prompt_max_chars=20000,
        hunk_context_lines=2,
        self_consistency_runs=votes,
        fulfilment_temperature=0.0,
        fulfilment_max_tokens=1000,
        fulfilment_timeout_seconds=5.0,
        fulfilment_prompt_max_chars=20000,
    )


@pytest.mark.asyncio
async def test_rejected_replies_are_logged_and_recorded(caplog) -> None:
    # The first reply paraphrases the changed line; the retry copies it verbatim.
    judge = _AlternatingJudge(["implements"], evidence=["return 1  # one", "+    return 1"])
    caplog.set_level(
        logging.INFO, logger="app.change_intelligence.analysis.scope_attribution_judge"
    )
    result = await attribute_hunks(
        LLMService(judge),
        parse_file_hunks("src/service.py", _PATCH),
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(1),
    )
    assert judge.calls == 2
    assert result["attributions"][0].judged
    assert result["rejections"] == [
        {
            "vote": 1,
            "attempt": 1,
            "model": "gpt-4.1",
            "chunk": ["src/service.py#1"],
            "rule": "evidence_not_verbatim",
            "hunk_id": "src/service.py#1",
            "detail": "return 1  # one",
            "reason": "evidence_lines are not verbatim changed lines for src/service.py#1",
        }
    ]
    logged = [row for row in caplog.records if "rejected" in row.getMessage()]
    assert [row.levelno for row in logged] == [logging.INFO]
    assert "rule=evidence_not_verbatim hunk=src/service.py#1" in logged[0].getMessage()


@pytest.mark.asyncio
async def test_two_agreeing_votes_skip_the_third() -> None:
    judge = _AlternatingJudge(["unrelated"])
    result = await attribute_hunks(
        LLMService(judge),
        parse_file_hunks("src/service.py", _PATCH),
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(3),
    )
    assert judge.calls == 2
    assert result["votes"] == 2
    assert result["disagreement"] is False


@pytest.mark.asyncio
async def test_disagreeing_votes_add_a_third() -> None:
    judge = _AlternatingJudge(["unrelated", "implements", "unrelated"])
    result = await attribute_hunks(
        LLMService(judge),
        parse_file_hunks("src/service.py", _PATCH),
        title="Compute",
        description=None,
        criteria=[(_AC, "The service returns one.")],
        settings=_settings(3),
    )
    assert judge.calls == 3
    assert result["votes"] == 3
    assert [item.role for item in result["attributions"]] == ["unrelated"]
    assert result["disagreement"] is True
    assert result["variations"][0]["hunk_id"] == "src/service.py#1"
