"""Deterministic Task Understanding from Team 2 / assembled context evidence.

An optional language-model reading can structure objectives and requirements.
Explicit task identity, mappings, and provenance stay on the deterministic result.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from hashlib import sha1
from uuid import uuid4

from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    RequirementKind,
    RequirementSourceKind,
    StructuredRequirement,
    TaskInformationGap,
    TaskUnderstandingResult,
)
from app.change_intelligence.schemas.context import (
    AnalysisContext,
    ProjectContext,
    SourceSystem,
    TaskContext,
)
from app.change_intelligence.services.task_understanding_llm import enrich_task_understanding
from app.llm.service import LLMService

# Verbs that look like actionable functional asks (domain-agnostic).
_INFER_ACTION_HINT = re.compile(
    r"\b(add|allow|apply|block|calculate|check|create|disable|enable|enforce|"
    r"ensure|fix|guard|handle|implement|improve|limit|prevent|provide|"
    r"reject|require|restore|return|support|update|validate|verify)\b",
    re.I,
)
_INFER_MAX_REQUIREMENTS = 6
_INFER_MIN_CHARS = 24


def _infer_functional_requirements_from_task(
    *,
    task_id: str,
    title: str | None,
    description: str | None,
) -> list[StructuredRequirement]:
    """Derive concise functional requirements when acceptance criteria are absent.

    Deterministic only — does not invent security, notifications, or integrations
    beyond behaviour reasonably stated in the title/description.
    """
    blobs: list[str] = []
    if isinstance(title, str) and title.strip():
        blobs.append(title.strip())
    if isinstance(description, str) and description.strip():
        blobs.append(description.strip())
    if not blobs:
        return []

    candidates: list[str] = []
    for blob in blobs:
        for chunk in re.split(r"[\n\r]+|(?<=[.!;])\s+", blob):
            text = " ".join(chunk.split()).strip(" -\t")
            if len(text) < _INFER_MIN_CHARS:
                continue
            # Prefer actionable sentences; keep a strong title as a last resort.
            if _INFER_ACTION_HINT.search(text) or blob is blobs[0]:
                if text not in candidates:
                    candidates.append(text)
            if len(candidates) >= _INFER_MAX_REQUIREMENTS:
                break
        if len(candidates) >= _INFER_MAX_REQUIREMENTS:
            break

    # Title alone is not enough unless it clearly states functional behaviour.
    if len(candidates) == 1 and blobs and candidates[0] == blobs[0].strip():
        if not _INFER_ACTION_HINT.search(candidates[0]):
            return []

    results: list[StructuredRequirement] = []
    for index, statement in enumerate(candidates[:_INFER_MAX_REQUIREMENTS], start=1):
        results.append(
            StructuredRequirement(
                requirement_id=f"req:inferred:{task_id}:{index}",
                statement=statement,
                kind=RequirementKind.DERIVED,
                source_kind=RequirementSourceKind.INFERRED_FROM_TASK,
                provenance=AnalysisFactProvenance(
                    source_system=SourceSystem.TEAM2,
                    source_record_ids=[task_id],
                    field_name="title_description",
                    method="deterministic_task_requirement_inference",
                ),
                related_task_ids=[task_id],
            )
        )
    return results


class TaskUnderstandingService:
    """Build a structured task view without inventing missing requirements."""

    def __init__(self, llm: LLMService | None = None) -> None:
        self._llm = llm

    def understand_task(
        self,
        task: TaskContext,
        *,
        project: ProjectContext | None = None,
        subtasks: list[TaskContext] | None = None,
        analyzed_at: datetime | None = None,
    ) -> TaskUnderstandingResult:
        now = analyzed_at or datetime.now(UTC)
        subtasks = subtasks or []
        requirements: list[StructuredRequirement] = []
        acceptance: list[StructuredRequirement] = []
        missing: list[TaskInformationGap] = []
        ambiguous: list[TaskInformationGap] = []

        requirements.append(
            StructuredRequirement(
                requirement_id=f"req:title:{task.task_id}",
                statement=task.title.strip(),
                kind=RequirementKind.EXPLICIT,
                source_kind=RequirementSourceKind.TITLE,
                provenance=AnalysisFactProvenance(
                    source_system=SourceSystem.TEAM2,
                    source_record_ids=[task.task_id],
                    field_name="title",
                    method="task_title",
                    explanation="Task title is an explicit Team 2 field, not a full specification.",
                ),
                related_task_ids=[task.task_id],
            )
        )

        if task.description and task.description.strip():
            requirements.append(
                StructuredRequirement(
                    requirement_id=f"req:description:{task.task_id}",
                    statement=task.description.strip(),
                    kind=RequirementKind.EXPLICIT,
                    source_kind=RequirementSourceKind.DESCRIPTION,
                    provenance=AnalysisFactProvenance(
                        source_system=SourceSystem.TEAM2,
                        source_record_ids=[task.task_id],
                        field_name="description",
                        method="task_description",
                    ),
                    related_task_ids=[task.task_id],
                )
            )
        else:
            missing.append(
                TaskInformationGap(
                    code="missing_description",
                    message="Task description was not supplied by Team 2.",
                    field_name="description",
                )
            )

        if task.acceptance_criteria:
            for index, criterion in enumerate(task.acceptance_criteria):
                text = criterion.strip()
                if not text:
                    continue
                item = StructuredRequirement(
                    requirement_id=f"req:ac:{task.task_id}:{index + 1}",
                    statement=text,
                    kind=RequirementKind.EXPLICIT,
                    source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION,
                    provenance=AnalysisFactProvenance(
                        source_system=SourceSystem.TEAM2,
                        source_record_ids=[task.task_id],
                        field_name="acceptance_criteria",
                        method="task_acceptance_criteria",
                    ),
                    related_task_ids=[task.task_id],
                )
                acceptance.append(item)
                requirements.append(item)
        else:
            missing.append(
                TaskInformationGap(
                    code="missing_acceptance_criteria",
                    message="No acceptance criteria were supplied by Team 2.",
                    field_name="acceptance_criteria",
                )
            )
            inferred = _infer_functional_requirements_from_task(
                task_id=task.task_id,
                title=task.title,
                description=task.description,
            )
            if inferred:
                requirements.extend(inferred)
            else:
                missing.append(
                    TaskInformationGap(
                        code="insufficient_requirement_context",
                        message=(
                            "No acceptance criteria were supplied and the task "
                            "title/description are too vague to derive reliable "
                            "functional requirements. Clarification is required."
                        ),
                        field_name="description",
                    )
                )

        for subtask in subtasks:
            requirements.append(
                StructuredRequirement(
                    requirement_id=f"req:subtask:{subtask.task_id}",
                    statement=subtask.title.strip(),
                    kind=RequirementKind.EXPLICIT,
                    source_kind=RequirementSourceKind.SUBTASK,
                    provenance=AnalysisFactProvenance(
                        source_system=SourceSystem.TEAM2,
                        source_record_ids=[subtask.task_id],
                        field_name="title",
                        method="subtask_title",
                    ),
                    related_task_ids=[task.task_id, subtask.task_id],
                )
            )

        if task.dependency_task_ids:
            for dep_id in task.dependency_task_ids:
                requirements.append(
                    StructuredRequirement(
                        requirement_id=f"req:dependency:{dep_id}",
                        statement=f"Depends on task {dep_id}",
                        kind=RequirementKind.EXPLICIT,
                        source_kind=RequirementSourceKind.DEPENDENCY,
                        provenance=AnalysisFactProvenance(
                            source_system=SourceSystem.TEAM2,
                            source_record_ids=[task.task_id, dep_id],
                            field_name="dependency_task_ids",
                            method="explicit_dependency",
                        ),
                        related_task_ids=[task.task_id, dep_id],
                    )
                )

        if project is not None:
            requirements.append(
                StructuredRequirement(
                    requirement_id=f"req:project:{project.project_id}",
                    statement=f"Belongs to project {project.name}",
                    kind=RequirementKind.EXPLICIT,
                    source_kind=RequirementSourceKind.PROJECT,
                    provenance=AnalysisFactProvenance(
                        source_system=SourceSystem.TEAM2,
                        source_record_ids=[project.project_id],
                        field_name="name",
                        method="project_context",
                    ),
                    related_task_ids=[task.task_id],
                )
            )

        if task.repository_ids:
            requirements.append(
                StructuredRequirement(
                    requirement_id=f"req:repos:{task.task_id}",
                    statement=(
                        "Task is associated with repositories: "
                        + ", ".join(task.repository_ids)
                    ),
                    kind=RequirementKind.EXPLICIT,
                    source_kind=RequirementSourceKind.REPOSITORY_ASSOCIATION,
                    provenance=AnalysisFactProvenance(
                        source_system=SourceSystem.TEAM2,
                        source_record_ids=[task.task_id, *task.repository_ids],
                        field_name="repository_ids",
                        method="task_repository_ids",
                    ),
                    related_task_ids=[task.task_id],
                )
            )

        if task.assignee_employee_id:
            requirements.append(
                StructuredRequirement(
                    requirement_id=f"req:assignee:{task.task_id}",
                    statement=f"Assigned employee: {task.assignee_employee_id}",
                    kind=RequirementKind.EXPLICIT,
                    source_kind=RequirementSourceKind.ASSIGNMENT,
                    provenance=AnalysisFactProvenance(
                        source_system=SourceSystem.TEAM2,
                        source_record_ids=[task.task_id, task.assignee_employee_id],
                        field_name="assignee_employee_id",
                        method="task_assignee",
                        explanation=(
                            "Assignment identifies ownership context only; it does not prove "
                            "the assignee authored every pull-request change."
                        ),
                    ),
                    related_task_ids=[task.task_id],
                )
            )
        else:
            missing.append(
                TaskInformationGap(
                    code="missing_assignee",
                    message="Task has no assignee_employee_id.",
                    field_name="assignee_employee_id",
                )
            )

        # Title-only tasks are incomplete specifications.
        if not task.description and not task.acceptance_criteria and not subtasks:
            ambiguous.append(
                TaskInformationGap(
                    code="title_only_specification",
                    message=(
                        "Only the task title is available as a functional requirement; "
                        "this is not a complete specification."
                    ),
                    field_name="title",
                )
            )

        has_inferred = any(
            item.source_kind == RequirementSourceKind.INFERRED_FROM_TASK
            for item in requirements
        )
        if not task.description and not task.acceptance_criteria and not has_inferred:
            completeness: str = "insufficient"
            summary = (
                "Task understanding is insufficient for confident scope analysis because "
                "description and acceptance criteria are missing."
            )
        elif missing:
            completeness = "partial"
            summary = (
                "Task understanding is partial: some explicit Team 2 fields are present, "
                "but important information is still missing."
                + (
                    " Functional requirements were inferred from the task title/"
                    "description for Scope Validation."
                    if has_inferred
                    else ""
                )
            )
        else:
            completeness = "complete"
            summary = (
                "Task understanding was assembled from available Team 2 fields without "
                "inventing unspecified requirements."
            )

        return TaskUnderstandingResult(
            task_id=task.task_id,
            title=task.title,
            description=task.description,
            status=task.status,
            project_id=task.project_id,
            project_name=project.name if project else None,
            parent_task_id=task.parent_task_id,
            subtask_ids=[item.task_id for item in subtasks],
            subtask_titles=[item.title for item in subtasks],
            dependency_task_ids=list(task.dependency_task_ids),
            repository_ids=list(task.repository_ids),
            assignee_employee_id=task.assignee_employee_id,
            created_by_employee_id=task.created_by_employee_id,
            requirements=requirements,
            acceptance_criteria=acceptance,
            allowed_paths=list(task.allowed_paths),
            missing_information=missing,
            ambiguous_information=ambiguous,
            completeness=completeness,  # type: ignore[arg-type]
            summary=summary,
            analyzed_at=now,
        )

    async def understand(
        self,
        task: TaskContext,
        *,
        project: ProjectContext | None = None,
        subtasks: list[TaskContext] | None = None,
        analyzed_at: datetime | None = None,
    ) -> TaskUnderstandingResult:
        """Deterministic understanding, plus a validated model reading when configured."""
        base = self.understand_task(
            task,
            project=project,
            subtasks=subtasks,
            analyzed_at=analyzed_at,
        )
        if self._llm is None:
            return base
        return await enrich_task_understanding(base, task, self._llm)

    async def understand_from_context(
        self, context: AnalysisContext, task_id: str
    ) -> TaskUnderstandingResult | None:
        task = None
        if context.task and context.task.task_id == task_id:
            task = context.task
        else:
            for candidate in [*context.subtasks, *context.related_tasks]:
                if candidate.task_id == task_id:
                    task = candidate
                    break
        if task is None:
            return None
        subtasks = [
            item
            for item in context.subtasks
            if item.parent_task_id == task.task_id
        ]
        project = context.project if context.project and context.project.project_id == task.project_id else None
        return await self.understand(
            task,
            project=project,
            subtasks=subtasks,
            analyzed_at=context.requested_at,
        )

    @staticmethod
    def new_analysis_id(prefix: str = "analysis", *parts: object) -> str:
        """Return an analysis id.

        Parts make the id a hash of the logical subject so the same analysis
        retries to the same id. A call with no parts keeps a unique id.
        """
        if not parts:
            return f"{prefix}:{uuid4().hex}"
        digest = sha1("|".join(str(part) for part in parts).encode()).hexdigest()
        return f"{prefix}:{digest}"
