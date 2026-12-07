"""Mocked Nemotron relevance notes for Module 9 test recommendations."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.change_intelligence.analysis.test_recommendation_llm import (
    FAILED_NOTE,
    INVALID_NOTE,
    PARTLY_REJECTED_NOTE,
    REJECTED_NOTE,
    TIMEOUT_NOTE,
    explain_test_recommendations,
)
from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    BASE_REVISION,
    HEAD_REVISION,
    REPOSITORY_ID,
    pull_request_id_for,
)
from app.change_intelligence.schemas.test_prioritization import TestPrioritizationResult
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.llm.errors import LLMNotConfiguredError, LLMTimeoutError, LLMUnavailableError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_CALL_REC = "testrec:64f1788bb34fb8b1"
_IMPORT_REC = "testrec:a32bb05f9371dd07"
_CHANGED = "shopcore/checkout.py"
_CALL_LINE = 'checkout("order-1")'
_IMPORT_LINE = "from shopcore.checkout import checkout"
_CALL_NOTE = (
    f'test_checkout_reserves_inventory calls {_CALL_LINE}, so it is relevant to the change in {_CHANGED}.'
)
_IMPORT_NOTE = (
    f"tests/test_checkout.py has {_IMPORT_LINE}, so it is relevant to the change in {_CHANGED}."
)


class _ScriptedModel:
    model = "nvidia/nemotron-3-ultra-550b-a55b"
    provider_name = "openai-compatible"

    def __init__(self, result: LLMCompletion | Exception) -> None:
        self.result = result
        self.requests: list[LLMCompletionRequest] = []

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.requests.append(request)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def connection_report(self, **kwargs: object) -> object:
        raise AssertionError(kwargs)


def _reply(explanations: list[dict[str, Any]]) -> LLMCompletion:
    return LLMCompletion(
        content=json.dumps({"explanations": explanations}),
        model="nvidia/nemotron-3-ultra-550b-a55b",
    )


def _entry(
    recommendation_id: str = _CALL_REC,
    changed_path: str = _CHANGED,
    evidence_excerpt: str = _CALL_LINE,
    explanation: str = _CALL_NOTE,
) -> dict[str, str]:
    return {
        "recommendation_id": recommendation_id,
        "changed_path": changed_path,
        "evidence_excerpt": evidence_excerpt,
        "explanation": explanation,
    }


def _service(result: LLMCompletion | Exception) -> tuple[LLMService, _ScriptedModel]:
    model = _ScriptedModel(result)
    return LLMService(model), model  # type: ignore[arg-type]


async def _recommendations(number: int = 88) -> TestPrioritizationResult:
    result = await create_acceptance_pipeline(store=InMemoryAnalysisReportStore()).run(
        AcceptancePipelineRequest(
            repository_id=REPOSITORY_ID,
            pull_request_number=number,
            pull_request_id=pull_request_id_for(number),
            base_revision=BASE_REVISION,
            head_revision=HEAD_REVISION,
        )
    )
    assert result.tests is not None and result.tests.recommendations is not None
    return result.tests.recommendations


@pytest.mark.asyncio
async def test_grounded_notes_explain_existing_recommendations_without_changing_them() -> None:
    recommendations = await _recommendations()
    before = recommendations.model_dump(mode="json")
    llm, model = _service(
        _reply(
            [
                _entry(),
                _entry(_IMPORT_REC, evidence_excerpt=_IMPORT_LINE, explanation=_IMPORT_NOTE),
            ]
        )
    )

    explained = await explain_test_recommendations(recommendations, llm)

    assert explained.sent == 2
    assert explained.rejected == 0
    assert explained.limitations == ()
    assert [(item.recommendation_id, item.test, item.changed_path, item.explanation) for item in explained.explanations] == [
        (_CALL_REC, "test_checkout_reserves_inventory", _CHANGED, _CALL_NOTE),
        (_IMPORT_REC, "tests/test_checkout.py", _CHANGED, _IMPORT_NOTE),
    ]
    assert recommendations.model_dump(mode="json") == before

    request = model.requests[0]
    assert request.temperature == 0
    assert request.disable_thinking is True
    system = request.messages[0].content
    for rule in (
        "never invent a test or recommendation",
        "copied character for character from one entry of that recommendation's evidence_lines",
        "names the test exactly as given in test, names changed_path, and contains evidence_excerpt verbatim",
        "Never paraphrase the excerpt",
        "do not write the words task or depend",
        "Do not claim the test was run, passed, failed, covers code",
    ):
        assert rule in system
    payload = json.loads(request.messages[1].content)
    by_id = {item["recommendation_id"]: item for item in payload["recommendations"]}
    assert list(by_id) == [item.recommendation_id for item in recommendations.recommendations]
    assert by_id[_CALL_REC]["test"] == "test_checkout_reserves_inventory"
    assert by_id[_CALL_REC]["evidence_lines"][0] == _CALL_LINE
    assert by_id[_IMPORT_REC]["test"] == "tests/test_checkout.py"
    assert _IMPORT_LINE in by_id[_IMPORT_REC]["evidence_lines"]
    for item in payload["recommendations"]:
        assert not {"priority", "score", "confidence"} & set(item)


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(_entry("testrec:invented"), id="invented-recommendation"),
        pytest.param(_entry(changed_path="shopcore/inventory.py",
                            explanation=_CALL_NOTE.replace(_CHANGED, "shopcore/inventory.py")),
                     id="path-not-in-recommendation"),
        pytest.param(_entry(evidence_excerpt="checkout('order-2')",
                            explanation=_CALL_NOTE.replace(_CALL_LINE, "checkout('order-2')")),
                     id="excerpt-not-in-evidence"),
        pytest.param(_entry(evidence_excerpt=f"{_CALL_LINE} Call through unambiguous name binding",
                            explanation=f"test_checkout_reserves_inventory shows {_CALL_LINE} Call through unambiguous name binding for {_CHANGED}."),
                     id="excerpt-spans-two-evidence-lines"),
        pytest.param(_entry(explanation=f"This test calls {_CALL_LINE} for {_CHANGED}."),
                     id="test-not-named"),
        pytest.param(_entry(_IMPORT_REC, evidence_excerpt=_IMPORT_LINE,
                            explanation=f"tests/test_checkout.py imports checkout from shopcore.checkout, "
                                        f"so it is relevant to the change in {_CHANGED}."),
                     id="live-paraphrased-import"),
        pytest.param(_entry(explanation=f"test_checkout_reserves_inventory calls {_CALL_LINE}, relevant to {_CHANGED}"
                                        " and shopcore/payments.py."),
                     id="unsupported-file"),
        pytest.param(_entry(explanation=f"{_CALL_NOTE} test_refund_flow is related too."),
                     id="unsupported-test"),
        pytest.param(_entry(explanation=f"{_CALL_NOTE} It depends on the inventory service."),
                     id="dependency-claim"),
        pytest.param(_entry(explanation=f"{_CALL_NOTE} It passes against this revision."),
                     id="execution-claim"),
        pytest.param(_entry(explanation=f"{_CALL_NOTE} It covers the checkout path."),
                     id="coverage-claim"),
        pytest.param(_entry(explanation=f"{_CALL_NOTE} It will catch reservation defects."),
                     id="defect-claim"),
        pytest.param(_entry(explanation=f"{_CALL_NOTE} This makes it a P2 test."),
                     id="changed-priority"),
    ],
)
@pytest.mark.asyncio
async def test_unsupported_explanations_are_rejected(entry: dict[str, str]) -> None:
    recommendations = await _recommendations()
    llm, _model = _service(_reply([entry]))
    explained = await explain_test_recommendations(recommendations, llm)
    assert explained.explanations == ()
    assert explained.rejected == 1
    assert explained.limitations == (REJECTED_NOTE,)


@pytest.mark.asyncio
async def test_only_one_note_per_recommendation_and_bad_entries_are_reported() -> None:
    recommendations = await _recommendations()
    llm, _model = _service(
        _reply([_entry(), _entry(explanation=f"{_CALL_NOTE} Again."), {"recommendation_id": _IMPORT_REC}])
    )
    explained = await explain_test_recommendations(recommendations, llm)
    assert [item.explanation for item in explained.explanations] == [_CALL_NOTE]
    assert explained.rejected == 2
    assert explained.limitations == (PARTLY_REJECTED_NOTE,)


@pytest.mark.parametrize(
    ("failure", "notes"),
    [
        (LLMTimeoutError(), (TIMEOUT_NOTE,)),
        (LLMUnavailableError(), (FAILED_NOTE,)),
        (LLMNotConfiguredError(), ()),
    ],
)
@pytest.mark.asyncio
async def test_model_failures_keep_recommendations_and_record_the_reason(
    failure: Exception, notes: tuple[str, ...]
) -> None:
    recommendations = await _recommendations()
    before = recommendations.model_dump(mode="json")
    llm, model = _service(failure)
    explained = await explain_test_recommendations(recommendations, llm)
    assert explained.explanations == ()
    assert explained.limitations == notes
    assert len(model.requests) == 1
    assert recommendations.model_dump(mode="json") == before


@pytest.mark.asyncio
async def test_invalid_json_is_ignored() -> None:
    recommendations = await _recommendations()
    llm, _model = _service(LLMCompletion(content="not json", model="nvidia/nemotron-3-ultra-550b-a55b"))
    explained = await explain_test_recommendations(recommendations, llm)
    assert explained.explanations == ()
    assert explained.limitations == (INVALID_NOTE,)


@pytest.mark.asyncio
async def test_no_recommendations_or_no_model_makes_no_call() -> None:
    recommendations = await _recommendations()
    empty = recommendations.model_copy(update={"recommendations": []})
    llm, model = _service(_reply([_entry()]))
    assert (await explain_test_recommendations(empty, llm)).sent == 0
    assert (await explain_test_recommendations(None, llm)).sent == 0
    assert (await explain_test_recommendations(recommendations, None)).sent == 0
    assert model.requests == []
