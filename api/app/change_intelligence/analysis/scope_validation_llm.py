"""Grounded language-model explanation for a deterministic Module 6 scope result.

Scope availability, classification, file evidence, mappings, and the Phase 4
analysis stay as the deterministic comparison produced them. A model sentence is
kept only when it quotes one changed file, one linked requirement, and that
file's evidence.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.change_intelligence.schemas.analysis import (
    FileChangeAnalysis,
    RequirementKind,
)
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    TaskScopeComparisonResult,
)
from app.llm.errors import LLMError, LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.service import LLMService

_MAX_RELATIONS = 4
_MIN_REQUIREMENT = 12
_MIN_EVIDENCE = 8

_SYSTEM_PROMPT = (
    "You explain how a changed file relates to a linked task requirement. "
    "Return one JSON object and no other text. "
    "Copy requirement_excerpt from the requirement and evidence_excerpt from the evidence. "
    "The explanation must include the file path and both excerpts. "
    "Do not name other files, tasks, dependencies, or requirement ids. "
    'Shape: {"relations": [{"path": string, "requirement_id": string, '
    '"requirement_excerpt": string, "evidence_excerpt": string, "explanation": string}]}.'
)


class _Relation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str = Field(min_length=1)
    requirement_id: str = Field(min_length=1)
    requirement_excerpt: str = Field(min_length=_MIN_REQUIREMENT, max_length=300)
    evidence_excerpt: str = Field(min_length=_MIN_EVIDENCE, max_length=300)
    explanation: str = Field(min_length=1, max_length=500)


async def explain_scope_comparison(
    result: TaskScopeComparisonResult,
    llm: LLMService | None,
) -> TaskScopeComparisonResult:
    """Return the deterministic scope result, with a grounded explanation appended."""
    if llm is None or result.availability != ScopeComparisonAvailability.AVAILABLE:
        return result
    links = _links(result)
    if not links:
        return result
    try:
        completion = await llm.complete(
            LLMCompletionRequest(
                messages=(
                    LLMMessage(role="system", content=_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=_user_prompt(links)),
                ),
                temperature=0,
                max_tokens=700,
                disable_thinking=True,
            )
        )
    except LLMNotConfiguredError:
        return result
    except LLMTimeoutError:
        return _limitation(
            result,
            "Language model scope explanation was not applied because the request timed out.",
        )
    except LLMError:
        return _limitation(
            result,
            "Language model scope explanation was not applied because the request failed.",
        )

    payload = _json_object(completion.content)
    if payload is None:
        return _limitation(
            result,
            "Language model scope explanation was not applied because the response was not valid JSON.",
        )
    accepted, rejected = _accepted(payload.get("relations"), links)
    if not accepted:
        if rejected:
            return _limitation(
                result,
                "Language model scope statements were omitted because they were not supported by the linked requirement and changed-file evidence.",
            )
        return result
    explanation = f"{result.explanation} {' '.join(accepted)}"
    updated = result.model_copy(update={"explanation": explanation})
    if rejected:
        return _limitation(
            updated,
            "Some language model scope statements were omitted because they were not supported by the linked requirement and changed-file evidence.",
        )
    return updated


def _links(result: TaskScopeComparisonResult) -> dict[tuple[str, str], dict[str, str]]:
    understanding = None if result.phase4_analysis is None else result.phase4_analysis.task_understanding
    if understanding is None:
        return {}
    requirements = {
        item.requirement_id: item
        for item in understanding.requirements
        if item.kind == RequirementKind.EXPLICIT
    }
    found: dict[tuple[str, str], dict[str, str]] = {}
    for file_analysis in result.file_classifications:
        evidence = _evidence_text(file_analysis)
        if len(evidence) < _MIN_EVIDENCE:
            continue
        for requirement_id in file_analysis.related_requirement_ids:
            requirement = requirements.get(requirement_id)
            if requirement is None or len(requirement.statement.strip()) < _MIN_REQUIREMENT:
                continue
            found[(file_analysis.path, requirement_id)] = {
                "path": file_analysis.path,
                "requirement_id": requirement_id,
                "requirement": requirement.statement.strip(),
                "evidence": evidence,
            }
    return found


def _evidence_text(file_analysis: FileChangeAnalysis) -> str:
    parts = [file_analysis.path]
    for item in file_analysis.evidence:
        if item.detail:
            parts.append(item.detail)
        parts.append(item.reference)
    return "\n".join(parts)


def _user_prompt(links: dict[tuple[str, str], dict[str, str]]) -> str:
    files = [
        {
            "path": item["path"],
            "requirement_id": item["requirement_id"],
            "requirement": item["requirement"],
            "evidence": item["evidence"][:4000],
        }
        for item in list(links.values())[:_MAX_RELATIONS]
    ]
    return json.dumps({"files": files}, ensure_ascii=True)


def _accepted(
    raw: Any, links: dict[tuple[str, str], dict[str, str]]
) -> tuple[list[str], int]:
    if not isinstance(raw, list):
        return [], 1 if raw not in (None, []) else 0
    accepted: list[str] = []
    rejected = 0
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if len(accepted) >= _MAX_RELATIONS:
            rejected += 1
            continue
        try:
            relation = _Relation.model_validate(item)
        except ValidationError:
            rejected += 1
            continue
        key = (relation.path.strip(), relation.requirement_id.strip())
        link = links.get(key)
        requirement_excerpt = " ".join(relation.requirement_excerpt.split())
        evidence_excerpt = " ".join(relation.evidence_excerpt.split())
        explanation = " ".join(relation.explanation.split())
        if (
            link is None
            or key in seen
            or not _contained(requirement_excerpt, link["requirement"])
            or not _contained(evidence_excerpt, link["evidence"])
            or relation.path.strip() not in explanation
            or not _contained(requirement_excerpt, explanation)
            or not _contained(evidence_excerpt, explanation)
            or _unsupported(explanation, link)
        ):
            rejected += 1
            continue
        seen.add(key)
        accepted.append(explanation)
    return accepted, rejected


def _unsupported(text: str, link: dict[str, str]) -> bool:
    allowed = f"{link['path']}\n{link['requirement']}\n{link['evidence']}".casefold()
    lowered = text.casefold()
    for word in ("depend", "task"):
        if word in lowered and word not in allowed:
            return True
    for fragment in re.findall(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+", text):
        if fragment.casefold() not in allowed:
            return True
    if re.search(r"req:[A-Za-z0-9_.:-]+", text) and link["requirement_id"] not in text:
        return True
    return False


def _contained(excerpt: str, source: str) -> bool:
    return " ".join(excerpt.casefold().split()) in " ".join(source.casefold().split())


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


def _limitation(result: TaskScopeComparisonResult, message: str) -> TaskScopeComparisonResult:
    if message in result.limitations:
        return result
    return result.model_copy(update={"limitations": [*result.limitations, message]})
