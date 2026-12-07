"""Validated language-model reading of an existing Module 4 task understanding.

The deterministic result remains the source of task identity, explicit mappings,
and provenance. Model text is added only when it is grounded in Team 2 fields.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    RequirementKind,
    RequirementSourceKind,
    StructuredRequirement,
    TaskInformationGap,
    TaskUnderstandingResult,
)
from app.change_intelligence.schemas.context import SourceSystem, TaskContext
from app.llm.errors import LLMError, LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.service import LLMService

_SOURCE_FIELDS = {
    "title": RequirementSourceKind.TITLE,
    "description": RequirementSourceKind.DESCRIPTION,
    "acceptance_criteria": RequirementSourceKind.ACCEPTANCE_CRITERION,
}
_MAX_ITEMS = 8
_MAX_STATEMENT = 500


class _ModelStatement(BaseModel):
    model_config = ConfigDict(extra="ignore")

    statement: str = Field(min_length=1, max_length=_MAX_STATEMENT)
    source_field: str


async def enrich_task_understanding(
    base: TaskUnderstandingResult,
    task: TaskContext,
    llm: LLMService,
) -> TaskUnderstandingResult:
    sources = _source_text(task)
    if not sources["description"] and not sources["acceptance_criteria"]:
        return base
    try:
        completion = await llm.complete(
            LLMCompletionRequest(
                messages=(
                    LLMMessage(role="system", content=_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=_user_prompt(task, sources)),
                ),
                temperature=0,
                max_tokens=700,
                disable_thinking=True,
            )
        )
    except LLMNotConfiguredError:
        return base
    except LLMTimeoutError:
        return _with_gap(
            base,
            "llm_timeout",
            "Task understanding kept the explicit Team 2 fields because the language model request timed out.",
        )
    except LLMError:
        return _with_gap(
            base,
            "llm_understanding_unavailable",
            "Task understanding kept the explicit Team 2 fields because the language model request failed.",
        )

    payload = _json_object(completion.content)
    if payload is None:
        return _with_gap(
            base,
            "llm_response_rejected",
            "Task understanding kept the explicit Team 2 fields because the language model response was not valid JSON.",
        )
    added, rejected = _accepted_statements(base, sources, payload)
    if not added:
        if rejected:
            return _with_gap(
                base,
                "llm_response_rejected",
                "Task understanding kept the explicit Team 2 fields because the language model statements were not supported by the task text.",
            )
        return base
    summary = base.summary
    model_summary = payload.get("summary")
    if isinstance(model_summary, str) and _grounded(model_summary, _corpus(sources)):
        summary = f"{base.summary} {model_summary.strip()}"
    result = base.model_copy(
        update={
            "requirements": [*base.requirements, *added],
            "acceptance_criteria": [
                *base.acceptance_criteria,
                *[
                    item
                    for item in added
                    if item.source_kind == RequirementSourceKind.ACCEPTANCE_CRITERION
                ],
            ],
            "summary": summary,
        }
    )
    if rejected:
        return _with_gap(
            result,
            "llm_statements_rejected",
            "Some language model statements were omitted because they were not supported by the task text.",
        )
    return result


_SYSTEM_PROMPT = (
    "You extract task understanding from supplied Team 2 fields. "
    "Return one JSON object and no other text. "
    "Copy statements from the supplied text. Do not paraphrase. "
    "Do not invent requirements, acceptance criteria, task ids, people, repositories, or mappings. "
    "Use source_field values title, description, or acceptance_criteria only. "
    'Shape: {"objective": string, "requirements": [{"statement": string, "source_field": string}], '
    '"acceptance_criteria": [{"statement": string, "source_field": "acceptance_criteria"}], '
    '"summary": string}.'
)


def _user_prompt(task: TaskContext, sources: dict[str, str]) -> str:
    payload = {
        "task_id": task.task_id,
        "title": sources["title"],
        "description": sources["description"] or None,
        "acceptance_criteria": [
            item.strip() for item in task.acceptance_criteria if item.strip()
        ],
        "dependency_task_ids": list(task.dependency_task_ids),
        "repository_ids": list(task.repository_ids),
    }
    return json.dumps(payload, ensure_ascii=True)


def _source_text(task: TaskContext) -> dict[str, str]:
    criteria = "\n".join(item.strip() for item in task.acceptance_criteria if item.strip())
    return {
        "title": task.title.strip(),
        "description": (task.description or "").strip(),
        "acceptance_criteria": criteria,
    }


def _corpus(sources: dict[str, str]) -> str:
    return "\n".join(text for text in sources.values() if text)


def _accepted_statements(
    base: TaskUnderstandingResult,
    sources: dict[str, str],
    payload: dict[str, Any],
) -> tuple[list[StructuredRequirement], int]:
    explicit = {item.statement.casefold() for item in base.requirements}
    seen = set(explicit)
    accepted: list[StructuredRequirement] = []
    rejected = 0
    candidates: list[tuple[str, str, str]] = []
    objective = payload.get("objective")
    if isinstance(objective, str) and objective.strip():
        field = _objective_field(objective, sources)
        if field is None:
            rejected += 1
        else:
            candidates.append((objective.strip(), field, "llm_objective"))
    for statement, field in _items(payload.get("requirements")):
        candidates.append((statement, field, "llm_task_understanding"))
    for statement, field in _items(payload.get("acceptance_criteria"), only="acceptance_criteria"):
        candidates.append((statement, field, "llm_task_understanding"))
    for statement, field, method in candidates:
        if len(accepted) >= _MAX_ITEMS:
            rejected += 1
            continue
        source_kind = _SOURCE_FIELDS.get(field)
        source_text = sources.get(field, "")
        normalized = " ".join(statement.split())
        key = normalized.casefold()
        if source_kind is None or not source_text or not normalized or len(normalized) > _MAX_STATEMENT:
            rejected += 1
            continue
        if not _grounded(normalized, source_text):
            rejected += 1
            continue
        if key in seen and method != "llm_objective":
            continue
        if key in {item.statement.casefold() for item in accepted}:
            continue
        seen.add(key)
        accepted.append(
            StructuredRequirement(
                requirement_id=f"req:llm:{field}:{base.task_id}:{len(accepted) + 1}",
                statement=normalized,
                kind=RequirementKind.DERIVED,
                source_kind=source_kind,
                provenance=AnalysisFactProvenance(
                    source_system=SourceSystem.TEAM2,
                    source_record_ids=[base.task_id],
                    field_name=field,
                    method=method,
                    explanation=(
                        "Statement was returned by the configured language model and "
                        "matched the explicit Team 2 field."
                    ),
                ),
                related_task_ids=[base.task_id],
            )
        )
    return accepted, rejected


def _items(value: Any, *, only: str | None = None) -> list[tuple[str, str]]:
    if not isinstance(value, list):
        return []
    found: list[tuple[str, str]] = []
    for raw in value:
        if not isinstance(raw, dict):
            found.append(("", ""))
            continue
        try:
            item = _ModelStatement.model_validate(raw)
        except ValidationError:
            found.append(("", ""))
            continue
        field = item.source_field.strip()
        if only is not None and field != only:
            found.append(("", ""))
            continue
        found.append((item.statement.strip(), field))
    return found


def _objective_field(objective: str, sources: dict[str, str]) -> str | None:
    for field in ("description", "acceptance_criteria", "title"):
        if sources[field] and _grounded(objective, sources[field]):
            return field
    return None


def _grounded(statement: str, source: str) -> bool:
    normalized_statement = " ".join(statement.casefold().split())
    normalized_source = " ".join(source.casefold().split())
    if len(normalized_statement) < 3 or not normalized_source:
        return False
    return normalized_statement in normalized_source


def _json_object(content: str) -> dict[str, Any] | None:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict):
        return None
    return value


def _with_gap(
    result: TaskUnderstandingResult, code: str, message: str
) -> TaskUnderstandingResult:
    if any(gap.code == code for gap in result.missing_information):
        return result
    return result.model_copy(
        update={
            "missing_information": [
                *result.missing_information,
                TaskInformationGap(code=code, message=message, field_name="description"),
            ]
        }
    )
