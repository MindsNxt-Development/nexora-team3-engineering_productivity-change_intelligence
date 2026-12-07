"""Module 4–6 model explanations in the acceptance pipeline and the POC dashboard."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    BASE_REVISION,
    HEAD_REVISION,
    OTHER_REPOSITORY_ID,
    REPOSITORY_ID,
    UNMAPPED_PULL_REQUEST_NUMBER,
    build_checkout_source_records,
    pull_request_id_for,
)
from app.change_intelligence.services import poc_dashboard
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    AcceptanceStageOverride,
    create_acceptance_pipeline,
)
from app.llm.errors import LLMTimeoutError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.openai_compatible import OpenAICompatibleLLMProvider
from app.llm.service import LLMService

GENERATED_AT = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
_CODE_KINDS = {"changed_functionality", "behaviour_change", "potential_issue"}


class _GroundedModel:
    """Answer each enricher with excerpts copied from the request it was sent."""

    model = _MODEL
    provider_name = "scripted"

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[str] = []

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        system = request.messages[0].content
        payload = json.loads(request.messages[1].content)
        module = (
            "task"
            if system.startswith("You extract task understanding")
            else "code"
            if system.startswith("You read pull-request diffs")
            else "tests"
            if system.startswith("You explain why an existing recommended test")
            else "scope"
        )
        self.calls.append(module)
        if self.error is not None:
            raise self.error
        reply = {
            "task": _task_reply,
            "code": _code_reply,
            "scope": _scope_reply,
            "tests": _tests_reply,
        }[module](payload)
        return LLMCompletion(content=json.dumps(reply), model=_MODEL, finish_reason="stop")

    def connection_report(self, **kwargs: object) -> object:
        raise AssertionError(kwargs)


def _task_reply(payload: dict[str, Any]) -> dict[str, Any]:
    words = payload["description"].split()
    return {
        "objective": " ".join(words[:6]),
        "requirements": [{"statement": " ".join(words[2:8]), "source_field": "description"}],
        "acceptance_criteria": [
            {"statement": payload["acceptance_criteria"][0], "source_field": "acceptance_criteria"}
        ],
        "summary": " ".join(words[2:8]),
    }


def _code_reply(payload: dict[str, Any]) -> dict[str, Any]:
    findings = []
    for item in payload["files"]:
        added = [
            line[1:].strip()
            for line in item["diff"].splitlines()
            if line.startswith("+") and len(line[1:].strip()) >= 9
        ]
        if added:
            findings.append(
                {
                    "path": item["path"],
                    "kind": "changed_functionality",
                    "evidence": added[0],
                    "explanation": f"{item['path']} adds {added[0]}",
                }
            )
    findings.append(
        {
            "path": "billing/invoice.py",
            "kind": "potential_issue",
            "evidence": "charges twice",
            "explanation": "billing/invoice.py charges twice",
        }
    )
    return {"findings": findings}


def _scope_reply(payload: dict[str, Any]) -> dict[str, Any]:
    relations = []
    for item in payload["files"]:
        requirement = item["requirement"][:20]
        evidence = max(item["evidence"].splitlines(), key=len)
        relations.append(
            {
                "path": item["path"],
                "requirement_id": item["requirement_id"],
                "requirement_excerpt": requirement,
                "evidence_excerpt": evidence,
                "explanation": f"{item['path']} relates to '{requirement}' through '{evidence}'",
            }
        )
    return {"relations": relations}


def _tests_reply(payload: dict[str, Any]) -> dict[str, Any]:
    explanations = []
    for item in payload["recommendations"]:
        path, excerpt = item["changed_paths"][0], item["evidence_lines"][0]
        explanations.append(
            {
                "recommendation_id": item["recommendation_id"],
                "changed_path": path,
                "evidence_excerpt": excerpt,
                "explanation": f"{item['test']} uses {excerpt}, so it is relevant to the change in {path}.",
            }
        )
    explanations.append(
        {
            "recommendation_id": "testrec:invented",
            "changed_path": "shopcore/checkout.py",
            "evidence_excerpt": "checkout(order_id)",
            "explanation": "test_new_flow uses checkout(order_id) for shopcore/checkout.py.",
        }
    )
    return {"explanations": explanations}


def _llm(model: _GroundedModel) -> LLMService:
    return LLMService(model)  # type: ignore[arg-type]


async def _run(
    number: int = 88,
    *,
    llm: LLMService | None = None,
    override: AcceptanceStageOverride | None = None,
):
    return await create_acceptance_pipeline(store=InMemoryAnalysisReportStore(), llm=llm).run(
        AcceptancePipelineRequest(
            repository_id=REPOSITORY_ID,
            pull_request_number=number,
            pull_request_id=pull_request_id_for(number),
            base_revision=BASE_REVISION,
            head_revision=HEAD_REVISION,
            generated_at=GENERATED_AT,
            override=override,
        )
    )


def _stable(value: Any) -> Any:
    """Drop wall-clock timestamps so two runs of the same pipeline compare equal."""
    if isinstance(value, dict):
        return {key: _stable(item) for key, item in value.items() if not key.endswith("_at")}
    if isinstance(value, list):
        return [_stable(item) for item in value]
    return value


def _dump(model: Any) -> Any:
    return None if model is None else _stable(model.model_dump(mode="json"))


def _module(result, name: str):
    assert result.model_explanations is not None
    return next(item for item in result.model_explanations.modules if item.module == name)


@pytest.mark.asyncio
async def test_model_explanations_are_added_beside_deterministic_results() -> None:
    model = _GroundedModel()
    enabled = await _run(llm=_llm(model))
    baseline = await _run()

    explanations = enabled.model_explanations
    assert explanations is not None
    assert enabled.model_explanation_error is None
    assert explanations.model == _MODEL
    assert sorted(model.calls) == ["code", "scope", "task", "tests"]
    assert explanations.model_calls == 4
    for name in ("task_understanding", "code_change", "scope", "test_recommendations"):
        module = _module(enabled, name)
        assert module.status == "applied", (name, module)
        assert module.model_calls == 1
        assert module.items

    task = _module(enabled, "task_understanding")
    assert {item.kind for item in task.items} >= {"objective", "requirement", "summary"}
    assert all(item.reference.startswith(f"{enabled.task_id}#") or item.reference == enabled.task_id for item in task.items)

    code = _module(enabled, "code_change")
    changed_paths = {item.path for item in enabled.context.changed_files}
    assert {item.reference for item in code.items} == changed_paths
    assert all("billing" not in item.statement for item in code.items)
    assert any("not supported by a changed-file diff" in note for note in code.limitations)

    scope = _module(enabled, "scope")
    assert all(item.kind == "scope_relation" for item in scope.items)
    assert any(path in scope.items[0].statement for path in changed_paths)

    tests = _module(enabled, "test_recommendations")
    recommended = [item.recommendation_id for item in enabled.tests.recommendations.recommendations]
    assert [item.reference for item in tests.items] == recommended
    assert all(item.kind == "test_relevance" for item in tests.items)
    assert all("test_new_flow" not in item.statement for item in tests.items)
    assert any("not supported by the recommendation evidence" in note for note in tests.limitations)

    assert baseline.model_explanations is None
    assert _dump(enabled.code_change) == _dump(baseline.code_change)
    assert _dump(enabled.impact) == _dump(baseline.impact)
    assert _dump(enabled.risk) == _dump(baseline.risk)
    assert _dump(enabled.tests) == _dump(baseline.tests)
    assert _dump(enabled.validation) == _dump(baseline.validation)
    assert _dump(enabled.readiness) == _dump(baseline.readiness)
    assert _dump(enabled.snapshot) == _dump(baseline.snapshot)


@pytest.mark.asyncio
async def test_module9_recommendations_keep_ids_priority_order_and_status() -> None:
    enabled = await _run(llm=_llm(_GroundedModel()))
    baseline = await _run()

    def shape(result):
        recommendations = result.tests.recommendations
        return (
            result.tests.status,
            recommendations.status,
            [
                (item.recommendation_id, item.priority, item.score, item.confidence, item.explanation)
                for item in recommendations.recommendations
            ],
        )

    assert shape(enabled) == shape(baseline)
    assert _module(enabled, "test_recommendations").status == "applied"


@pytest.mark.asyncio
async def test_risk_readiness_and_module12_never_receive_model_text() -> None:
    model = _GroundedModel()
    result = await _run(llm=_llm(model))
    assert result.model_explanations is not None
    # Task statements are verbatim task excerpts by design; code and scope
    # statements are composed by the model and must not appear anywhere downstream.
    statements = [
        item.statement
        for module in result.model_explanations.modules
        if module.module != "task_understanding"
        for item in module.items
    ]
    assert statements
    downstream = json.dumps(
        [
            result.code_change.model_dump(mode="json"),
            result.impact.model_dump(mode="json"),
            result.risk.model_dump(mode="json"),
            result.tests.model_dump(mode="json"),
            result.validation.model_dump(mode="json"),
            result.readiness.model_dump(mode="json"),
            result.snapshot.model_dump(mode="json"),
        ]
    )
    assert "req:llm:" not in downstream
    assert "relates to '" not in downstream
    assert "so it is relevant to the change" not in downstream

    analysis = result.code_change.analyses[0]
    assert all(item.kind.value == "explicit" for item in analysis.task_understanding.requirements)
    assert all(
        evidence.kind not in _CODE_KINDS
        for item in analysis.file_analyses
        for evidence in item.evidence
    )
    assert result.impact.scope is not None
    for text in statements:
        assert text not in downstream
    assert not any("language model" in item.lower() for item in result.impact.limitations)
    assert len(model.calls) == 4


@pytest.mark.asyncio
async def test_timeout_keeps_deterministic_results_and_records_the_limitation() -> None:
    model = _GroundedModel(error=LLMTimeoutError())
    result = await _run(llm=_llm(model))
    baseline = await _run()

    assert result.model_explanations is not None
    assert {item.status for item in result.model_explanations.modules} == {"timeout"}
    assert all(not item.items for item in result.model_explanations.modules)
    assert any(
        "timed out" in note
        for module in result.model_explanations.modules
        for note in module.limitations
    )
    assert result.model_explanations.model_calls == 4
    assert _dump(result.readiness) == _dump(baseline.readiness)
    assert _dump(result.risk) == _dump(baseline.risk)
    assert _dump(result.tests) == _dump(baseline.tests)
    assert _dump(result.snapshot) == _dump(baseline.snapshot)


@pytest.mark.asyncio
async def test_invalid_test_explanation_reply_keeps_recommendations() -> None:
    class _BrokenTests(_GroundedModel):
        async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
            if request.messages[0].content.startswith("You explain why an existing recommended test"):
                self.calls.append("tests")
                return LLMCompletion(content="no json here", model=_MODEL)
            return await super().complete(request)

    result = await _run(llm=_llm(_BrokenTests()))
    baseline = await _run()
    tests = _module(result, "test_recommendations")
    assert tests.status == "rejected"
    assert tests.items == []
    assert "not valid JSON" in tests.limitations[0]
    assert _module(result, "code_change").status == "applied"
    assert _dump(result.tests) == _dump(baseline.tests)
    assert _dump(result.readiness) == _dump(baseline.readiness)


@pytest.mark.asyncio
async def test_unconfigured_model_makes_no_calls_and_keeps_results() -> None:
    unconfigured = LLMService(
        OpenAICompatibleLLMProvider(
            base_url="https://integrate.api.nvidia.com/v1",
            api_key="",
            model=_MODEL,
            timeout_seconds=120,
        )
    )
    result = await _run(llm=unconfigured)
    baseline = await _run()
    assert result.model_explanations is not None
    assert {item.status for item in result.model_explanations.modules} == {"not_configured"}
    assert result.model_explanations.model_calls == 0
    assert _dump(result.readiness) == _dump(baseline.readiness)
    assert _dump(result.snapshot) == _dump(baseline.snapshot)


@pytest.mark.asyncio
async def test_unmapped_pull_request_only_explains_repository_test_recommendations() -> None:
    model = _GroundedModel()
    result = await _run(UNMAPPED_PULL_REQUEST_NUMBER, llm=_llm(model))
    assert result.model_explanations is not None
    statuses = {item.module: item.status for item in result.model_explanations.modules}
    assert statuses == {
        "task_understanding": "skipped",
        "code_change": "skipped",
        "scope": "skipped",
        "test_recommendations": "applied",
    }
    assert result.model_explanations.model_calls == 1
    assert model.calls == ["tests"]


@pytest.mark.asyncio
async def test_unverified_tests_stage_is_withheld_from_the_test_explainer() -> None:
    model = _GroundedModel()
    result = await _run(
        llm=_llm(model),
        override=AcceptanceStageOverride(stage="tests", repository_id=OTHER_REPOSITORY_ID),
    )
    tests = _module(result, "test_recommendations")
    assert tests.status == "skipped"
    assert "tests=repository_mismatch" in tests.limitations[0]
    assert "tests" not in model.calls
    assert sorted(model.calls) == ["code", "scope", "task"]


@pytest.mark.asyncio
async def test_unverified_impact_is_withheld_from_the_scope_explainer() -> None:
    model = _GroundedModel()
    result = await _run(
        llm=_llm(model),
        override=AcceptanceStageOverride(stage="impact", repository_id=OTHER_REPOSITORY_ID),
    )
    scope = _module(result, "scope")
    assert scope.status == "skipped"
    assert "impact=repository_mismatch" in scope.limitations[0]
    assert _module(result, "task_understanding").status == "applied"
    assert _module(result, "code_change").status == "applied"
    assert sorted(model.calls) == ["code", "task", "tests"]


@pytest.mark.asyncio
async def test_dashboard_shows_model_explanations_without_changing_decisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(poc_dashboard, "_cache", None)
    baseline = await poc_dashboard.get_poc_dashboard(refresh=True)
    model = _GroundedModel()
    monkeypatch.setattr(poc_dashboard, "build_llm_service", lambda: _llm(model))
    enabled = await poc_dashboard.get_poc_dashboard(refresh=True)

    before = {row.pull_request_number: row for row in baseline.pull_requests}
    after = {row.pull_request_number: row for row in enabled.pull_requests}
    assert set(after) == set(build_checkout_source_records().pull_requests)
    for number in after:
        assert after[number].readiness == before[number].readiness
        assert after[number].risk == before[number].risk
        assert after[number].scope == before[number].scope
        assert after[number].impact == before[number].impact
        assert after[number].report_sections == before[number].report_sections
        assert after[number].files == before[number].files
        assert after[number].tests == before[number].tests
        assert after[number].validation == before[number].validation

    mapped = after[88].model_explanations
    assert mapped.available is True
    assert mapped.model == _MODEL
    assert mapped.model_calls == 4
    assert mapped.notice and "do not change" in mapped.notice and "test recommendations" in mapped.notice
    assert [item.title for item in mapped.modules] == [
        "Task understanding (Module 4)",
        "Code change analysis (Module 5)",
        "Scope validation (Module 6)",
        "Test recommendations (Module 9)",
    ]
    assert all(item.status == "applied" and item.items for item in mapped.modules)

    unmapped = after[89].model_explanations
    assert unmapped.model_calls == 1
    assert [item.status for item in unmapped.modules] == ["skipped", "skipped", "skipped", "applied"]

    assert len(model.calls) == sum(row.model_explanations.model_calls for row in after.values())
    assert {item.status for item in before[88].model_explanations.modules} == {"not_configured"}
    assert before[88].model_explanations.model_calls == 0
