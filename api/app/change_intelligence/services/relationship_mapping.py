"""Resolve explicit CI relationships and normalize assignment history."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.change_intelligence.providers.contracts import (
    ProjectTaskProvider,
    ReferenceResolution,
)
from app.change_intelligence.providers.errors import ProviderError
from app.change_intelligence.schemas.context import (
    AssignmentState,
    DataQualityCode,
    DataQualityIssue,
    EmployeeTaskRelationship,
    EmployeeTaskRole,
    PullRequestBundle,
    PullRequestContext,
    ResolutionStatus,
    SourceSystem,
    TaskAssignmentContext,
    TaskAssociationContext,
    TaskContext,
    TaskReferenceContext,
    TaskReferenceLocation,
    TaskResolutionMethod,
    TaskActivityContext,
)


@dataclass(frozen=True)
class TaskAssociationResult:
    context: TaskAssociationContext
    task: TaskContext | None
    provider_error: ProviderError | None = None
    data_quality_issues: tuple[DataQualityIssue, ...] = ()


class RelationshipMappingService:
    """Use source-supplied IDs only; file names and actor similarity are never clues."""

    async def resolve_task_for_bundle(
        self,
        bundle: PullRequestBundle,
        provider: ProjectTaskProvider,
        *,
        requested_at: datetime | None = None,
        requested_task_id: str | None = None,
    ) -> TaskAssociationResult:
        return await self.resolve_task_for_pull_request(
            bundle.pull_request,
            provider,
            branch_references=[
                *bundle.base.task_references,
                *bundle.head.task_references,
            ],
            requested_at=requested_at,
            requested_task_id=requested_task_id,
        )

    async def resolve_task_for_pull_request(
        self,
        pull_request: PullRequestContext,
        provider: ProjectTaskProvider,
        *,
        branch_references: list[TaskReferenceContext] | None = None,
        requested_at: datetime | None = None,
        requested_task_id: str | None = None,
    ) -> TaskAssociationResult:
        resolved_at = requested_at or datetime.now(UTC)
        requested = (requested_task_id or "").strip()
        pr_references = [
            reference.model_copy(
                update={"location": TaskReferenceLocation.PULL_REQUEST_METADATA}
            )
            for reference in pull_request.task_references
        ]
        branch_refs = [
            reference.model_copy(
                update={"location": TaskReferenceLocation.BRANCH_METADATA}
            )
            for reference in (branch_references or [])
        ]
        explicit_ids = list(
            dict.fromkeys(ref.task_id for ref in [*pr_references, *branch_refs])
        )

        provider_resolution: ReferenceResolution[TaskContext] | None = None
        provider_error: ProviderError | None = None
        try:
            provider_resolution = await provider.resolve_task_for_pull_request(
                pull_request.repository_id, pull_request.number
            )
        except ProviderError as exc:
            provider_error = exc

        provider_ids = self._provider_candidate_ids(provider_resolution)
        candidates = list(dict.fromkeys([*explicit_ids, *provider_ids]))
        method = self._explicit_method(pr_references, branch_refs)

        if len(explicit_ids) > 1:
            return self._unresolved(
                pull_request,
                resolved_at,
                ResolutionStatus.CONFLICTING,
                TaskResolutionMethod.NONE,
                candidates,
                pr_references,
                branch_refs,
                "PR and branch metadata contain different explicit task IDs.",
                provider_error,
                issue=DataQualityIssue(
                    code=DataQualityCode.CONFLICTING_TASK_REFERENCE,
                    entity_type="task_association",
                    source_id=pull_request.pull_request_id,
                    message="Conflicting task IDs were supplied by explicit metadata.",
                    candidate_source_ids=explicit_ids,
                ),
            )

        if explicit_ids:
            explicit_id = explicit_ids[0]
            try:
                task = await provider.get_task(explicit_id)
            except ProviderError as exc:
                return self._unresolved(
                    pull_request,
                    resolved_at,
                    ResolutionStatus.UNAVAILABLE,
                    method,
                    candidates,
                    pr_references,
                    branch_refs,
                    "An explicit task ID was supplied, but Team 2 could not verify it.",
                    provider_error or exc,
                )
            if task is None:
                return self._unresolved(
                    pull_request,
                    resolved_at,
                    ResolutionStatus.MISSING,
                    method,
                    candidates,
                    pr_references,
                    branch_refs,
                    "The explicit task ID was not found by Team 2.",
                    provider_error,
                )
            if self._provider_conflicts_with_explicit(provider_resolution, explicit_id):
                conflicting_ids = list(dict.fromkeys([explicit_id, *provider_ids]))
                return self._unresolved(
                    pull_request,
                    resolved_at,
                    ResolutionStatus.CONFLICTING,
                    method,
                    conflicting_ids,
                    pr_references,
                    branch_refs,
                    "The explicit metadata task ID conflicts with Team 2's PR association.",
                    provider_error,
                    issue=DataQualityIssue(
                        code=DataQualityCode.CONFLICTING_TASK_REFERENCE,
                        entity_type="task_association",
                        source_id=pull_request.pull_request_id,
                        message="Explicit metadata and Team 2 identify different tasks.",
                        candidate_source_ids=conflicting_ids,
                    ),
                )
            return TaskAssociationResult(
                context=TaskAssociationContext(
                    task_id=task.task_id,
                    status=ResolutionStatus.RESOLVED,
                    method=method,
                    candidate_task_ids=[task.task_id],
                    pull_request_references=pr_references,
                    branch_references=branch_refs,
                    explanation="Resolved from an explicit source-owned task ID.",
                    resolved_at=resolved_at,
                ),
                task=task,
                provider_error=provider_error,
            )

        if requested:
            try:
                task = await provider.get_task(requested)
            except ProviderError as exc:
                return self._unresolved(
                    pull_request,
                    resolved_at,
                    ResolutionStatus.UNAVAILABLE,
                    TaskResolutionMethod.REQUESTED_TASK,
                    [requested],
                    pr_references,
                    branch_refs,
                    "A requested task ID was supplied, but Team 2 could not verify it.",
                    exc,
                )
            if task is None:
                return self._unresolved(
                    pull_request,
                    resolved_at,
                    ResolutionStatus.MISSING,
                    TaskResolutionMethod.REQUESTED_TASK,
                    [requested],
                    pr_references,
                    branch_refs,
                    "The requested task ID was not found by Team 2.",
                    provider_error,
                )
            return TaskAssociationResult(
                context=TaskAssociationContext(
                    task_id=task.task_id,
                    status=ResolutionStatus.RESOLVED,
                    method=TaskResolutionMethod.REQUESTED_TASK,
                    candidate_task_ids=[task.task_id],
                    pull_request_references=pr_references,
                    branch_references=branch_refs,
                    explanation=(
                        "Resolved from the requested task ID. "
                        "The configured PR-to-task map is only a fallback."
                    ),
                    resolved_at=resolved_at,
                ),
                task=task,
                provider_error=provider_error,
            )

        if provider_error is not None:
            return self._unresolved(
                pull_request,
                resolved_at,
                ResolutionStatus.UNAVAILABLE,
                TaskResolutionMethod.NONE,
                [],
                pr_references,
                branch_refs,
                "No explicit metadata task ID was available and Team 2 was unavailable.",
                provider_error,
            )

        assert provider_resolution is not None
        if provider_resolution.status == ResolutionStatus.RESOLVED:
            task = provider_resolution.value
            if task is None and provider_resolution.source_id:
                try:
                    task = await provider.get_task(provider_resolution.source_id)
                except ProviderError as exc:
                    return self._unresolved(
                        pull_request,
                        resolved_at,
                        ResolutionStatus.UNAVAILABLE,
                        TaskResolutionMethod.TEAM2_PROVIDER,
                        candidates,
                        pr_references,
                        branch_refs,
                        "Team 2 returned a task ID but could not load the task record.",
                        exc,
                    )
            if task is not None:
                if (
                    provider_resolution.source_id is not None
                    and provider_resolution.source_id != task.task_id
                ):
                    conflicting_ids = [provider_resolution.source_id, task.task_id]
                    return self._unresolved(
                        pull_request,
                        resolved_at,
                        ResolutionStatus.CONFLICTING,
                        TaskResolutionMethod.TEAM2_PROVIDER,
                        conflicting_ids,
                        pr_references,
                        branch_refs,
                        "Team 2's task record conflicts with its source reference ID.",
                        None,
                    )
                return TaskAssociationResult(
                    context=TaskAssociationContext(
                        task_id=task.task_id,
                        status=ResolutionStatus.RESOLVED,
                        method=TaskResolutionMethod.TEAM2_PROVIDER,
                        candidate_task_ids=[task.task_id],
                        pull_request_references=pr_references,
                        branch_references=branch_refs,
                        explanation="Resolved from Team 2's explicit PR-to-task association.",
                        resolved_at=resolved_at,
                    ),
                    task=task,
                )
            return self._unresolved(
                pull_request,
                resolved_at,
                ResolutionStatus.MISSING,
                TaskResolutionMethod.TEAM2_PROVIDER,
                candidates,
                pr_references,
                branch_refs,
                "Team 2 reported a task association but supplied no resolvable task record.",
                None,
            )

        return self._unresolved(
            pull_request,
            resolved_at,
            provider_resolution.status,
            TaskResolutionMethod.TEAM2_PROVIDER,
            candidates,
            pr_references,
            branch_refs,
            provider_resolution.message
            or "no task linked",
            None,
        )

    @staticmethod
    def assignment_history(
        task: TaskContext,
        activities: list[TaskActivityContext],
    ) -> tuple[list[TaskAssignmentContext], list[TaskAssignmentContext], list[DataQualityIssue]]:
        """Keep current task state separate from activity-derived history."""
        ordered = sorted(activities, key=lambda item: (item.occurred_at, item.activity_id))
        transitions = [
            activity
            for activity in ordered
            if activity.new_assignee_employee_id or activity.previous_assignee_employee_id
        ]
        history: list[TaskAssignmentContext] = []
        issues: list[DataQualityIssue] = []
        prior_employee_id: str | None = None

        for index, activity in enumerate(transitions):
            old_id = activity.previous_assignee_employee_id
            new_id = activity.new_assignee_employee_id
            if old_id and prior_employee_id and old_id != prior_employee_id:
                issues.append(
                    DataQualityIssue(
                        code=DataQualityCode.CONFLICTING_ASSIGNMENT,
                        entity_type="task_assignment",
                        source_id=activity.activity_id,
                        message="Assignment history does not continue from the previous assignee.",
                        candidate_source_ids=[prior_employee_id, old_id],
                        source=SourceSystem.TEAM2,
                    )
                )

            next_transition = transitions[index + 1] if index + 1 < len(transitions) else None
            if new_id:
                is_final = next_transition is None
                if is_final and new_id == task.assignee_employee_id:
                    state = AssignmentState.CURRENT
                elif is_final:
                    state = AssignmentState.CONFLICTING
                else:
                    state = AssignmentState.HISTORICAL
                history.append(
                    TaskAssignmentContext(
                        task_id=task.task_id,
                        employee_id=new_id,
                        state=state,
                        assigned_at=activity.occurred_at,
                        unassigned_at=next_transition.occurred_at if next_transition else None,
                        source_record_id=activity.activity_id,
                    )
                )
                prior_employee_id = new_id
            elif old_id:
                history.append(
                    TaskAssignmentContext(
                        task_id=task.task_id,
                        employee_id=old_id,
                        state=AssignmentState.HISTORICAL,
                        assigned_at=None,
                        unassigned_at=activity.occurred_at,
                        source_record_id=activity.activity_id,
                    )
                )
                prior_employee_id = None

        current: list[TaskAssignmentContext] = []
        if task.assignee_employee_id:
            matching_history = next(
                (
                    item
                    for item in reversed(history)
                    if item.employee_id == task.assignee_employee_id
                    and item.state == AssignmentState.CURRENT
                ),
                None,
            )
            current.append(
                TaskAssignmentContext(
                    task_id=task.task_id,
                    employee_id=task.assignee_employee_id,
                    state=AssignmentState.CURRENT,
                    assigned_at=matching_history.assigned_at if matching_history else None,
                    source_record_id=task.task_id,
                )
            )
            if history and history[-1].employee_id != task.assignee_employee_id:
                issues.append(
                    DataQualityIssue(
                        code=DataQualityCode.CONFLICTING_ASSIGNMENT,
                        entity_type="task_assignment",
                        source_id=task.task_id,
                        message=(
                            "The current task assignee differs from the final assignment-history event; "
                            "both values were retained."
                        ),
                        candidate_source_ids=[
                            history[-1].employee_id,
                            task.assignee_employee_id,
                        ],
                        source=SourceSystem.TEAM2,
                    )
                )
        elif history and history[-1].state == AssignmentState.CURRENT:
            history[-1] = history[-1].model_copy(
                update={"state": AssignmentState.CONFLICTING}
            )
            issues.append(
                DataQualityIssue(
                    code=DataQualityCode.CONFLICTING_ASSIGNMENT,
                    entity_type="task_assignment",
                    source_id=task.task_id,
                    message="Assignment history has an assignee while current task state is unassigned.",
                    candidate_source_ids=[history[-1].employee_id],
                    source=SourceSystem.TEAM2,
                )
            )
        return current, history, issues

    @staticmethod
    def employee_task_relationships(
        task: TaskContext,
        activities: list[TaskActivityContext],
        assignments: list[TaskAssignmentContext],
    ) -> list[EmployeeTaskRelationship]:
        relationships = [
            EmployeeTaskRelationship(
                employee_id=assignment.employee_id,
                task_id=task.task_id,
                role=(
                    EmployeeTaskRole.CURRENT_ASSIGNEE
                    if assignment.state == AssignmentState.CURRENT
                    else EmployeeTaskRole.HISTORICAL_ASSIGNEE
                ),
                state=assignment.state,
                source_record_id=assignment.source_record_id,
            )
            for assignment in assignments
        ]
        if task.created_by_employee_id:
            relationships.append(
                EmployeeTaskRelationship(
                    employee_id=task.created_by_employee_id,
                    task_id=task.task_id,
                    role=EmployeeTaskRole.TASK_CREATOR,
                    source_record_id=task.task_id,
                )
            )
        relationships.extend(
            EmployeeTaskRelationship(
                employee_id=activity.actor_employee_id,
                task_id=task.task_id,
                role=EmployeeTaskRole.ACTIVITY_ACTOR,
                source_record_id=activity.activity_id,
            )
            for activity in activities
            if activity.actor_employee_id
        )
        unique: dict[tuple[str, str, str], EmployeeTaskRelationship] = {}
        for relationship in relationships:
            key = (
                relationship.employee_id,
                relationship.task_id,
                relationship.role.value,
            )
            unique.setdefault(key, relationship)
        return list(unique.values())

    @staticmethod
    def _provider_candidate_ids(
        resolution: ReferenceResolution[TaskContext] | None,
    ) -> list[str]:
        if resolution is None:
            return []
        values = [*resolution.candidate_source_ids]
        if resolution.source_id:
            values.append(resolution.source_id)
        if resolution.value is not None:
            values.append(resolution.value.task_id)
        return list(dict.fromkeys(values))

    @staticmethod
    def _provider_conflicts_with_explicit(
        resolution: ReferenceResolution[TaskContext] | None,
        explicit_id: str,
    ) -> bool:
        if resolution is None:
            return False
        if resolution.status in (
            ResolutionStatus.RESOLVED,
            ResolutionStatus.AMBIGUOUS,
            ResolutionStatus.CONFLICTING,
            ResolutionStatus.MISSING,
        ):
            return any(
                candidate != explicit_id
                for candidate in RelationshipMappingService._provider_candidate_ids(
                    resolution
                )
            )
        return False

    @staticmethod
    def _explicit_method(
        pr_references: list[TaskReferenceContext],
        branch_references: list[TaskReferenceContext],
    ) -> TaskResolutionMethod:
        if pr_references:
            return TaskResolutionMethod.PULL_REQUEST_METADATA
        if branch_references:
            return TaskResolutionMethod.BRANCH_METADATA
        return TaskResolutionMethod.TEAM2_PROVIDER

    @staticmethod
    def _unresolved(
        pull_request: PullRequestContext,
        resolved_at: datetime,
        status: ResolutionStatus,
        method: TaskResolutionMethod,
        candidates: list[str],
        pr_references: list[TaskReferenceContext],
        branch_references: list[TaskReferenceContext],
        explanation: str,
        provider_error: ProviderError | None,
        *,
        issue: DataQualityIssue | None = None,
    ) -> TaskAssociationResult:
        return TaskAssociationResult(
            context=TaskAssociationContext(
                task_id=None,
                status=status,
                method=method,
                candidate_task_ids=candidates,
                pull_request_references=pr_references,
                branch_references=branch_references,
                explanation=explanation,
                resolved_at=resolved_at,
            ),
            task=None,
            provider_error=provider_error,
            data_quality_issues=(issue,) if issue is not None else (),
        )
