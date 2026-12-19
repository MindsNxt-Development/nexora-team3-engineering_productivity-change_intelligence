"""Module 4–6 model explanations in the acceptance pipeline and the POC dashboard."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest


@pytest.fixture(autouse=True)
def enable_model_explanations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI_MODEL_EXPLANATIONS", "true")
    from app.core.config import get_settings

    get_settings.cache_clear()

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
            else "attribution"
            if system.startswith("You attribute pull-request hunks")
            else "fulfilment"
            if system.startswith("You assess whether each acceptance criterion")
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
            "attribution": _attribution_reply,
            "fulfilment": _fulfilment_reply,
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


def _fulfilment_reply(payload: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for item in payload.get("criteria") or []:
        has_impl = bool(item.get("implementation_hunks"))
        has_test = bool(item.get("test_hunks"))
        if has_impl and has_test:
            label = "delivered_by_pr"
        elif has_impl:
            label = "partially_delivered"
        elif item.get("baseline_excerpts"):
            label = "already_on_base"
        else:
            label = "not_delivered"
        rows.append(
            {
                "requirement_id": item.get("requirement_id"),
                "label": label,
                "rationale": "Judged from the attributed hunks supplied for this criterion.",
            }
        )
    return {"criteria": rows}


def _attribution_reply(payload: dict[str, Any]) -> dict[str, Any]:
    criterion_ids = [item["id"] for item in payload["task"]["acceptance_criteria"]]
    hunks = []
    for hunk in payload["hunks"]:
        changed = list(hunk.get("changed_lines") or [])
        hunks.append(
            {
                "hunk_id": hunk["hunk_id"],
                "what_it_does": "The changed lines alter the recorded file.",
                "role": "test" if hunk.get("path_kind") == "test" else "supports",
                "serves_criteria": criterion_ids,
                "evidence_lines": changed[:1],
            }
        )
    return {"hunks": hunks}


def _grounded_claim(payload: dict[str, Any], evidence_id: str) -> str:
    items = (payload.get("evidence_package") or {}).get("items") or []
    excerpt = next(
        (str(item.get("excerpt") or "") for item in items if item.get("evidence_id") == evidence_id),
        "",
    )
    words = [
        word.strip(".,:;()\"'")
        for word in excerpt.split()
        if len(word.strip(".,:;()\"'")) > 3
        and "." not in word
        and "/" not in word
    ]
    cited = " ".join(words[:4]) or "changed implementation"
    return f"Adds {cited}."


def _scope_reply(payload: dict[str, Any]) -> dict[str, Any]:
    if "evidence_package" in payload:
        items = payload["evidence_package"].get("items") or []
        evidence_ids = [
            item.get("evidence_id")
            for item in items
            if item.get("kind") == "diff" and item.get("evidence_id")
        ]
        evidence_id = evidence_ids[0] if evidence_ids else None
        requirement = payload.get("requirement") or {}
        interpretation = {
            "expected_behaviour": requirement.get("statement") or "The requested behaviour.",
            "inputs_outputs": "The changed lines describe the inputs and outputs.",
            "preconditions": "The changed lines state the preconditions.",
            "state_changes": "The changed lines describe the state change.",
            "success_failure": "The changed lines distinguish success from failure.",
            "error_handling": "The changed lines include the error path.",
            "observable_evidence": "The cited diff is the observable evidence.",
        }
        if evidence_id is None:
            return {
                "assessments": [
                    {
                        "requirement_id": requirement.get("requirement_id"),
                        "classification": "insufficient_evidence",
                        "rationale": "No changed diff evidence was available.",
                        "evidence_refs": [],
                    }
                ]
            }
        return {
            "assessments": [
                {
                    "requirement_id": requirement.get("requirement_id"),
                    "interpretation": interpretation,
                    "classification": "implements",
                    "rationale": "The changed implementation addresses this requirement.",
                    "evidence_refs": [evidence_id],
                    "direct_implementation": [
                        {
                            "description": _grounded_claim(payload, evidence_id),
                            "evidence_refs": [evidence_id],
                        }
                    ],
                    "supporting_functionality": [],
                    "missing_functionality": [],
                    "unrelated_changes": [],
                }
            ]
        }
    if "evidence_catalogue" in payload:
        evidence_id = next(
            (
                key
                for key, item in payload["evidence_catalogue"].items()
                if item["kind"] == "diff"
            ),
            None,
        )
        if evidence_id is None:
            return {
                "assessments": [
                    {
                        "requirement_id": item["requirement_id"],
                        "classification": "insufficient_evidence",
                        "rationale": "No changed diff evidence was available.",
                        "evidence_refs": [],
                    }
                    for item in payload.get(
                        "requirements", payload["task"].get("requirements", [])
                    )
                ]
            }
        return {
            "assessments": [
                {
                    "requirement_id": item["requirement_id"],
                    "classification": "implements",
                    "rationale": "The changed implementation addresses this requirement.",
                    "evidence_refs": [evidence_id],
                    "direct_implementation": [
                        {
                            "description": "Adds the requested behaviour.",
                            "evidence_refs": [evidence_id],
                        }
                    ],
                    "supporting_functionality": [],
                    "missing_functionality": [],
                    "unrelated_changes": [],
                }
                for item in payload.get(
                    "requirements", payload["task"].get("requirements", [])
                )
            ]
        }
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
    assert sorted(call for call in model.calls if call not in {"scope", "attribution", "fulfilment"}) == [
        "code",
        "task",
        "tests",
    ]
    assert model.calls.count("fulfilment") >= 1
    assert explanations.model_calls == 3
    for name in ("task_understanding", "code_change", "test_recommendations"):
        module = _module(enabled, name)
        assert module.status == "applied", (name, module)
        assert module.model_calls == 1
        assert module.items

    task = _module(enabled, "task_understanding")
    assert {item.kind for item in task.items} >= {"objective", "requirement", "summary"}
    assert all(
        item.reference.startswith(f"{enabled.task_id}#")
        or item.reference == enabled.task_id
        for item in task.items
    )

    code = _module(enabled, "code_change")
    changed_paths = {item.path for item in enabled.context.changed_files}
    assert {item.reference for item in code.items} == changed_paths
    assert all("billing" not in item.statement for item in code.items)
    assert any("not supported by a changed-file diff" in note for note in code.limitations)

    scope = _module(enabled, "scope")
    assert scope.status == "skipped"
    assert not scope.items
    assert "impact.scope.semantic_scope" in scope.limitations[0]

    tests = _module(enabled, "test_recommendations")
    recommended = [item.recommendation_id for item in enabled.tests.recommendations.recommendations]
    assert [item.reference for item in tests.items] == recommended
    assert all(item.kind == "test_relevance" for item in tests.items)
    assert all("test_new_flow" not in item.statement for item in tests.items)
    assert any("not supported by the recommendation evidence" in note for note in tests.limitations)

    assert baseline.model_explanations is None
    assert _dump(enabled.code_change) == _dump(baseline.code_change)
    assert enabled.impact.scope is not None and baseline.impact.scope is not None
    assert enabled.impact.scope.file_classifications == baseline.impact.scope.file_classifications
    assert enabled.impact.scope.mapping == baseline.impact.scope.mapping
    assert enabled.impact.scope.semantic_scope is not None
    assert all(
        item.assessment_method == "llm"
        for item in enabled.impact.scope.semantic_scope.requirements
    )
    assert enabled.risk is not None and baseline.risk is not None
    assert _dump(enabled.tests) == _dump(baseline.tests)
    assert _dump(enabled.validation) == _dump(baseline.validation)
    # Scope judging is model-backed. A no-judge baseline may differ in readiness
    # once hunk attribution publishes a verdict; explanation text must still stay out.
    assert enabled.readiness is not None
    readiness_text = json.dumps(_dump(enabled.readiness))
    assert "language model" not in readiness_text.lower()
    assert enabled.snapshot is not None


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
    assert result.impact.scope.semantic_scope is not None
    assert all(
        item.assessment_method == "llm"
        for item in result.impact.scope.semantic_scope.requirements
    )
    for text in statements:
        assert text not in downstream
    assert not any("language model" in item.lower() for item in result.impact.limitations)
    assert sorted(call for call in model.calls if call not in {"scope", "attribution", "fulfilment"}) == [
        "code",
        "task",
        "tests",
    ]
    assert model.calls.count("fulfilment") >= 1


@pytest.mark.asyncio
async def test_timeout_keeps_deterministic_results_and_records_the_limitation() -> None:
    model = _GroundedModel(error=LLMTimeoutError())
    result = await _run(llm=_llm(model))
    baseline = await _run()

    assert result.model_explanations is not None
    statuses = {item.module: item.status for item in result.model_explanations.modules}
    assert statuses["task_understanding"] == "timeout"
    assert statuses["code_change"] == "timeout"
    assert statuses["test_recommendations"] == "timeout"
    assert statuses["scope"] == "skipped"
    assert all(not item.items for item in result.model_explanations.modules)
    assert any(
        "timed out" in note
        for module in result.model_explanations.modules
        for note in module.limitations
    )
    assert result.model_explanations.model_calls == 3
    assert result.impact.scope is not None and baseline.impact.scope is not None
    assert result.impact.scope.semantic_scope is not None
    assert baseline.impact.scope.semantic_scope is not None
    assert [item.classification for item in result.impact.scope.semantic_scope.requirements] == [
        item.classification for item in baseline.impact.scope.semantic_scope.requirements
    ]
    decision = result.impact.scope.semantic_scope.scope_decision
    assert decision is not None
    assert decision.analysis_status == "analysis_failed"
    assert decision.scope_verdict is None
    assert decision.analysis_failure_reason == "AI provider unavailable: timeout"
    assert any(
        "timeout" in item
        for item in result.impact.scope.semantic_scope.limitations
    )
    assert _dump(result.tests) == _dump(baseline.tests)
    assert result.snapshot is not None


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
    statuses = {item.module: item.status for item in result.model_explanations.modules}
    assert statuses["scope"] == "skipped"
    assert all(
        statuses[name] == "not_configured"
        for name in ("task_understanding", "code_change", "test_recommendations")
    )
    assert result.model_explanations.model_calls == 0
    assert _dump(result.readiness) == _dump(baseline.readiness)
    assert _dump(result.risk) == _dump(baseline.risk)
    assert result.snapshot is not None and baseline.snapshot is not None
    assert result.impact.scope is not None and baseline.impact.scope is not None
    assert result.impact.scope.file_classifications == baseline.impact.scope.file_classifications
    assert result.impact.scope.overall_classification == baseline.impact.scope.overall_classification
    assert result.impact.scope.semantic_scope is not None
    assert any(
        "model is not configured" in item
        for item in result.impact.scope.semantic_scope.limitations
    )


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
    assert sorted(call for call in model.calls if call not in {"scope", "attribution", "fulfilment"}) == ["code", "task"]
    assert model.calls.count("fulfilment") >= 1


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
    """Baseline must be unconfigured regardless of ambient LLM_PROVIDER / API keys."""
    poc_dashboard.clear_poc_dashboard_cache()
    unconfigured = LLMService(
        OpenAICompatibleLLMProvider(
            base_url="https://integrate.api.nvidia.com/v1",
            api_key="",
            model=_MODEL,
            timeout_seconds=120,
        )
    )
    monkeypatch.setattr(poc_dashboard, "build_llm_service", lambda: unconfigured)
    baseline = await poc_dashboard.get_poc_dashboard(refresh=True)
    model = _GroundedModel()
    monkeypatch.setattr(poc_dashboard, "build_llm_service", lambda: _llm(model))
    enabled = await poc_dashboard.get_poc_dashboard(refresh=True)

    before = {row.pull_request_number: row for row in baseline.pull_requests}
    after = {row.pull_request_number: row for row in enabled.pull_requests}
    assert set(after) == set(build_checkout_source_records().pull_requests)
    for number in after:
        # The unconfigured baseline cannot judge hunks. A configured judge may
        # change scope and readiness; explanations still must not rewrite the
        # deterministic impact, file, test, or validation records.
        assert after[number].scope.semantic is not None
        assert after[number].scope.semantic.available is True
        assert after[number].impact == before[number].impact
        assert after[number].files == before[number].files
        assert after[number].tests == before[number].tests
        assert after[number].validation == before[number].validation
        assert after[number].risk is not None

    mapped = after[88].model_explanations
    assert mapped.available is True
    assert mapped.model == _MODEL
    assert mapped.model_calls == 3
    assert mapped.notice and "do not change" in mapped.notice and "test recommendations" in mapped.notice
    assert [item.title for item in mapped.modules] == [
        "Task understanding (Module 4)",
        "Code change analysis (Module 5)",
        "Scope validation (Module 6)",
        "Test recommendations (Module 9)",
    ]
    module_statuses = {item.module: item.status for item in mapped.modules}
    assert module_statuses["scope"] == "skipped"
    assert all(
        module_statuses[name] == "applied"
        for name in ("task_understanding", "code_change", "test_recommendations")
    )

    unmapped = after[89].model_explanations
    assert unmapped.model_calls == 1
    assert [item.status for item in unmapped.modules] == ["skipped", "skipped", "skipped", "applied"]

    fulfilment_calls = model.calls.count("fulfilment")
    attribution_calls = model.calls.count("attribution")
    assert fulfilment_calls >= 1
    assert attribution_calls >= 1
    assert len(model.calls) == (
        sum(row.model_explanations.model_calls for row in after.values())
        + fulfilment_calls
        + attribution_calls
    )
    before_statuses = {
        item.module: item.status for item in before[88].model_explanations.modules
    }
    assert before_statuses["scope"] == "skipped"
    assert all(
        before_statuses[name] == "not_configured"
        for name in ("task_understanding", "code_change", "test_recommendations")
    )
    assert before[88].model_explanations.model_calls == 0
