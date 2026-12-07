"""Mocked Nemotron readings for Module 4 task understanding."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.change_intelligence.schemas.context import TaskContext
from app.change_intelligence.services.task_understanding import TaskUnderstandingService
from app.llm.errors import LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletion, LLMCompletionRequest
from app.llm.service import LLMService

_WHEN = datetime(2026, 12, 7, tzinfo=UTC)
_TASK_ID = "team2:task:ci-fixture-phase4-rich"
_DESCRIPTION = (
    "Implement the Change Intelligence context assembly service under "
    "api/app/change_intelligence/services/context_assembly.py and expose "
    "changed-file diffs for pull-request analysis."
)
_ACCEPTANCE = "Add context_assembly.py service that returns AnalysisContext."


class _ScriptedModel:
    def __init__(self, result: LLMCompletion | Exception) -> None:
        self.result = result
        self.requests: list[LLMCompletionRequest] = []
        self.model = "nvidia/nemotron-3-ultra-550b-a55b"
        self.provider_name = "openai-compatible"

    async def complete(self, request: LLMCompletionRequest) -> LLMCompletion:
        self.requests.append(request)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def connection_report(self, **kwargs: object) -> object:
        raise AssertionError(kwargs)


def _task(**overrides: object) -> TaskContext:
    values: dict[str, object] = {
        "task_id": _TASK_ID,
        "project_id": "team2:project:shopcore",
        "title": "Implement normalized context assembly service",
        "description": _DESCRIPTION,
        "acceptance_criteria": [_ACCEPTANCE],
        "dependency_task_ids": ["team2:task:subtask-1"],
        "repository_ids": ["github:repo:shopcore"],
        "status": "in_progress",
        "assignee_employee_id": "team1:employee:mina",
    }
    values.update(overrides)
    return TaskContext(**values)  # type: ignore[arg-type]


def _service(result: LLMCompletion | Exception) -> tuple[TaskUnderstandingService, _ScriptedModel]:
    model = _ScriptedModel(result)
    return TaskUnderstandingService(llm=LLMService(model)), model


def _completion(payload: dict[str, object]) -> LLMCompletion:
    return LLMCompletion(
        content=json.dumps(payload),
        model="nvidia/nemotron-3-ultra-550b-a55b",
        finish_reason="stop",
    )


@pytest.mark.asyncio
async def test_validated_model_reading_preserves_identity_and_explicit_fields() -> None:
    service, model = _service(
        _completion(
            {
                "objective": "Implement the Change Intelligence context assembly service",
                "requirements": [
                    {
                        "statement": "expose changed-file diffs for pull-request analysis",
                        "source_field": "description",
                    }
                ],
                "acceptance_criteria": [
                    {"statement": _ACCEPTANCE, "source_field": "acceptance_criteria"}
                ],
                "summary": "expose changed-file diffs for pull-request analysis.",
            }
        )
    )
    result = await service.understand(_task(), analyzed_at=_WHEN)

    assert result.task_id == _TASK_ID
    assert result.dependency_task_ids == ["team2:task:subtask-1"]
    assert result.repository_ids == ["github:repo:shopcore"]
    assert result.assignee_employee_id == "team1:employee:mina"
    assert result.completeness in {"complete", "partial"}
    explicit = [item for item in result.requirements if item.kind.value == "explicit"]
    derived = [item for item in result.requirements if item.kind.value == "derived"]
    assert any(item.provenance.method == "task_title" for item in explicit)
    assert any(item.statement == _DESCRIPTION for item in explicit)
    assert [item.statement for item in result.acceptance_criteria] == [_ACCEPTANCE]
    assert [item.statement for item in derived] == [
        "Implement the Change Intelligence context assembly service",
        "expose changed-file diffs for pull-request analysis",
    ]
    assert all(item.provenance.source_record_ids == [_TASK_ID] for item in derived)
    assert all(item.related_task_ids == [_TASK_ID] for item in derived)
    assert derived[0].provenance.method == "llm_objective"
    assert "expose changed-file diffs" in result.summary
    assert model.requests[0].disable_thinking is True
    assert model.requests[0].max_tokens == 700


@pytest.mark.asyncio
async def test_timeout_keeps_the_deterministic_task() -> None:
    service, _model = _service(LLMTimeoutError())
    result = await service.understand(_task(), analyzed_at=_WHEN)
    deterministic = TaskUnderstandingService().understand_task(_task(), analyzed_at=_WHEN)

    assert result.task_id == deterministic.task_id
    assert result.requirements == deterministic.requirements
    assert result.acceptance_criteria == deterministic.acceptance_criteria
    assert result.dependency_task_ids == deterministic.dependency_task_ids
    assert result.completeness == deterministic.completeness
    assert [gap.code for gap in result.missing_information] == ["llm_timeout"]


@pytest.mark.asyncio
async def test_invalid_model_response_is_rejected() -> None:
    service, _model = _service(
        LLMCompletion(content="Here is the task.", model="nvidia/nemotron-3-ultra-550b-a55b")
    )
    result = await service.understand(_task(), analyzed_at=_WHEN)
    assert [gap.code for gap in result.missing_information] == ["llm_response_rejected"]
    assert all(item.kind.value == "explicit" for item in result.requirements)


@pytest.mark.asyncio
async def test_ungrounded_statements_are_dropped() -> None:
    service, _model = _service(
        _completion(
            {
                "objective": "Implement the Change Intelligence context assembly service",
                "requirements": [
                    {
                        "statement": "Notify the finance team by pager.",
                        "source_field": "description",
                    }
                ],
                "acceptance_criteria": [],
                "summary": "Notify the finance team by pager.",
            }
        )
    )
    result = await service.understand(_task(), analyzed_at=_WHEN)
    assert any(gap.code == "llm_statements_rejected" for gap in result.missing_information)
    assert all("pager" not in item.statement.casefold() for item in result.requirements)
    assert any(item.provenance.method == "llm_objective" for item in result.requirements)


@pytest.mark.asyncio
async def test_missing_description_and_acceptance_criteria_does_not_call_the_model() -> None:
    service, model = _service(
        LLMCompletion(content="{}", model="nvidia/nemotron-3-ultra-550b-a55b")
    )
    task = _task(description=None, acceptance_criteria=[])
    result = await service.understand(task, analyzed_at=_WHEN)
    assert model.requests == []
    assert result.completeness == "insufficient"
    assert any(gap.code == "missing_description" for gap in result.missing_information)
    assert any(gap.code == "missing_acceptance_criteria" for gap in result.missing_information)


@pytest.mark.asyncio
async def test_unconfigured_model_matches_the_deterministic_result() -> None:
    service, model = _service(LLMNotConfiguredError())
    result = await service.understand(_task(), analyzed_at=_WHEN)
    deterministic = TaskUnderstandingService().understand_task(_task(), analyzed_at=_WHEN)
    assert result == deterministic
    assert model.requests


@pytest.mark.asyncio
async def test_understand_without_a_model_matches_the_deterministic_result() -> None:
    task = _task()
    assert await TaskUnderstandingService().understand(task, analyzed_at=_WHEN) == (
        TaskUnderstandingService().understand_task(task, analyzed_at=_WHEN)
    )
