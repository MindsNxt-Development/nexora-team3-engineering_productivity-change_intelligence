from __future__ import annotations

from dataclasses import replace

import pytest

from app.change_intelligence.providers import ReferenceResolution, create_mock_providers
from app.change_intelligence.providers.errors import ProviderUnavailableError
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    ASSIGNEE_EMPLOYEE_ID,
    CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER,
    CONFLICTING_ASSIGNMENT_TASK_ID,
    CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER,
    HISTORICAL_EMPLOYEE_ID,
    MISSING_EMPLOYEE_ID,
    MISSING_EMPLOYEE_PULL_REQUEST_NUMBER,
    MISSING_REFERENCE_PULL_REQUEST_NUMBER,
    PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    SECOND_PULL_REQUEST_NUMBER,
    SECOND_REPOSITORY_ID,
    SECOND_REPOSITORY_PULL_REQUEST_NUMBER,
    SUBTASK_ID,
    TASK_ID,
    MockProjectTaskProvider,
)
from app.change_intelligence.schemas.context import (
    AssignmentState,
    CompletenessStatus,
    DataQualityCode,
    ProviderState,
    ResolutionStatus,
    SourceSystem,
    TaskResolutionMethod,
)
from app.change_intelligence.providers.mock import MockPullRequestProvider
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService


@pytest.mark.asyncio
async def test_context_normalizes_relationships_and_preserves_source_roles() -> None:
    context = await ChangeIntelligenceService(create_mock_providers()).get_context(
        REPOSITORY_ID, PULL_REQUEST_NUMBER
    )

    assert context.completeness.status == CompletenessStatus.PARTIAL
    assert context.task is not None and context.task.task_id == TASK_ID
    assert context.task_association.status == ResolutionStatus.RESOLVED
    assert context.task_association.method == TaskResolutionMethod.PULL_REQUEST_METADATA
    assert context.task_assignee is not None
    assert context.task_assignee.employee_id == ASSIGNEE_EMPLOYEE_ID
    assert context.task_creator is not None
    assert context.task_creator.employee_id != context.task_assignee.employee_id
    assert context.pull_request.creator is not None
    assert len(context.pull_request.contributors) == 3
    assert len(context.commits) == 2
    assert all(commit.author is not None for commit in context.commits)

    assert {item.repository_id for item in context.repositories} == {
        REPOSITORY_ID,
        SECOND_REPOSITORY_ID,
    }
    assert {item.task_id for item in context.subtasks} == {SUBTASK_ID}
    assert {item.number for item in context.related_pull_requests} == {
        SECOND_PULL_REQUEST_NUMBER,
        SECOND_REPOSITORY_PULL_REQUEST_NUMBER,
    }
    assert len({item.commit_sha for item in context.related_commits}) == 3
    assert len(context.task_commit_relationships) == 5
    assert {item.repository_id for item in context.task_repository_relationships} == {
        REPOSITORY_ID,
        SECOND_REPOSITORY_ID,
    }

    assert context.current_assignments[0].employee_id == ASSIGNEE_EMPLOYEE_ID
    assert context.assignment_history[0].employee_id == HISTORICAL_EMPLOYEE_ID
    assert context.assignment_history[0].state == AssignmentState.HISTORICAL
    assert context.assignment_history[-1].state == AssignmentState.CURRENT
    assert any(employee.manager_employee_id for employee in context.employees)
    assert any(
        relationship.employee_id == ASSIGNEE_EMPLOYEE_ID
        and relationship.task_id == SUBTASK_ID
        for relationship in context.employee_task_relationships
    )
    assert {item.status for item in context.task_pull_request_relationships} >= {
        ResolutionStatus.RESOLVED,
        ResolutionStatus.AMBIGUOUS,
        ResolutionStatus.CONFLICTING,
    }
    assert any(
        issue.code == DataQualityCode.CONFLICTING_ASSIGNMENT
        for issue in context.data_quality_issues
    )


@pytest.mark.asyncio
async def test_branch_task_metadata_is_used_after_pr_metadata_priority() -> None:
    context = await ChangeIntelligenceService(create_mock_providers()).get_context(
        SECOND_REPOSITORY_ID, SECOND_REPOSITORY_PULL_REQUEST_NUMBER
    )

    assert context.task is not None
    assert context.task.task_id == TASK_ID
    assert context.task_association.method == TaskResolutionMethod.BRANCH_METADATA
    assert context.task_association.branch_references[0].task_id == TASK_ID


@pytest.mark.asyncio
async def test_missing_and_ambiguous_associations_are_not_guessed() -> None:
    service = ChangeIntelligenceService(create_mock_providers())

    missing = await service.get_context(REPOSITORY_ID, MISSING_REFERENCE_PULL_REQUEST_NUMBER)
    ambiguous = await service.get_context(REPOSITORY_ID, AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER)

    assert missing.task is None
    assert missing.task_association.status == ResolutionStatus.MISSING
    assert missing.task_association.candidate_task_ids == []
    assert ambiguous.task is None
    assert ambiguous.task_association.status == ResolutionStatus.AMBIGUOUS
    assert set(ambiguous.task_association.candidate_task_ids) == {TASK_ID, SUBTASK_ID}


@pytest.mark.asyncio
async def test_conflicting_pr_and_branch_references_remain_unresolved() -> None:
    context = await ChangeIntelligenceService(create_mock_providers()).get_context(
        REPOSITORY_ID, CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER
    )

    assert context.task is None
    assert context.task_association.status == ResolutionStatus.CONFLICTING
    assert set(context.task_association.candidate_task_ids) == {TASK_ID, SUBTASK_ID}
    assert any(
        issue.code == DataQualityCode.CONFLICTING_TASK_REFERENCE
        for issue in context.data_quality_issues
    )


@pytest.mark.asyncio
async def test_explicit_metadata_conflicting_with_team2_is_not_preferred_silently() -> None:
    providers = create_mock_providers()
    other_task = await providers.project_task.get_task(SUBTASK_ID)
    assert other_task is not None
    task_provider = MockProjectTaskProvider(
        resolution_overrides={
            (REPOSITORY_ID, PULL_REQUEST_NUMBER): ReferenceResolution(
                status=ResolutionStatus.RESOLVED,
                source_id=SUBTASK_ID,
                value=other_task,
            )
        }
    )
    service = ChangeIntelligenceService(replace(providers, project_task=task_provider))

    context = await service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)

    assert context.task is None
    assert context.task_association.status == ResolutionStatus.CONFLICTING
    assert set(context.task_association.candidate_task_ids) == {TASK_ID, SUBTASK_ID}


class DuplicatePullRequestProvider(MockPullRequestProvider):
    async def list_pull_requests(self, repository_id: str | None = None):
        records = await super().list_pull_requests(repository_id)
        if repository_id == REPOSITORY_ID:
            return [*records, records[0]]
        return records


@pytest.mark.asyncio
async def test_duplicate_pr_records_are_reported_and_not_repeated_in_relationships() -> None:
    providers = create_mock_providers()
    context = await ChangeIntelligenceService(
        replace(providers, pull_request=DuplicatePullRequestProvider())
    ).get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)

    target_relationships = [
        item
        for item in context.task_pull_request_relationships
        if item.pull_request_id == context.pull_request.pull_request_id
    ]
    assert len(target_relationships) == 1
    assert any(
        issue.code == DataQualityCode.DUPLICATE_SOURCE_RECORD
        and issue.entity_type == "pull_request"
        for issue in context.data_quality_issues
    )


class SparsePullRequestProvider(MockPullRequestProvider):
    async def get_pull_request_bundle(self, repository_id: str, pull_request_number: int):
        bundle = await super().get_pull_request_bundle(repository_id, pull_request_number)
        if bundle is None or pull_request_number != PULL_REQUEST_NUMBER:
            return bundle
        pull_request = bundle.pull_request.model_copy(update={"creator": None})
        commits = [
            bundle.commits[0].model_copy(update={"author": None, "authored_at": None}),
            *bundle.commits[1:],
        ]
        changed_files = [
            bundle.changed_files[0].model_copy(update={"diff": None}),
            *bundle.changed_files[1:],
        ]
        return bundle.model_copy(
            update={
                "pull_request": pull_request,
                "commits": commits,
                "changed_files": changed_files,
            }
        )


@pytest.mark.asyncio
async def test_missing_optional_github_metadata_is_preserved_and_reported() -> None:
    providers = create_mock_providers()
    context = await ChangeIntelligenceService(
        replace(providers, pull_request=SparsePullRequestProvider())
    ).get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)

    assert context.pull_request.creator is None
    assert context.commits[0].author is None
    assert context.changed_files[0].diff is None
    assert context.completeness.status == CompletenessStatus.PARTIAL
    assert {issue.entity_type for issue in context.data_quality_issues} >= {
        "pull_request_creator",
        "commit_metadata",
        "changed_file_diff",
    }


@pytest.mark.asyncio
async def test_missing_employee_reference_is_retained_and_reported() -> None:
    context = await ChangeIntelligenceService(create_mock_providers()).get_context(
        REPOSITORY_ID, MISSING_EMPLOYEE_PULL_REQUEST_NUMBER
    )

    assert context.task is not None
    assert context.task_assignee is None
    assert any(
        item.entity_type == "employee" and item.source_id == MISSING_EMPLOYEE_ID
        for item in context.completeness.unresolved_references
    )


@pytest.mark.asyncio
async def test_conflicting_assignment_history_keeps_current_and_historical_values() -> None:
    context = await ChangeIntelligenceService(create_mock_providers()).get_context(
        SECOND_REPOSITORY_ID, CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER
    )

    assert context.task is not None
    assert context.task.task_id == CONFLICTING_ASSIGNMENT_TASK_ID
    assert context.task_association.method == TaskResolutionMethod.TEAM2_PROVIDER
    assert context.current_assignments[0].employee_id == ASSIGNEE_EMPLOYEE_ID
    assert context.assignment_history[-1].employee_id == HISTORICAL_EMPLOYEE_ID
    assert context.assignment_history[-1].state == AssignmentState.CONFLICTING
    issue = next(
        issue
        for issue in context.data_quality_issues
        if issue.code == DataQualityCode.CONFLICTING_ASSIGNMENT
    )
    assert set(issue.candidate_source_ids) == {ASSIGNEE_EMPLOYEE_ID, HISTORICAL_EMPLOYEE_ID}


class FailingTaskProvider(MockProjectTaskProvider):
    async def resolve_task_for_pull_request(self, repository_id: str, pull_request_number: int):
        raise ProviderUnavailableError(SourceSystem.TEAM2, "Team 2 fixture is offline.")


class FailingTaskActivityProvider(MockProjectTaskProvider):
    async def list_task_activity(self, task_id: str):
        raise ProviderUnavailableError(SourceSystem.TEAM2, "Task activity is unavailable.")


@pytest.mark.asyncio
async def test_provider_failure_preserves_explicitly_resolved_task_and_reports_partial() -> None:
    providers = create_mock_providers()
    service = ChangeIntelligenceService(replace(providers, project_task=FailingTaskProvider()))

    context = await service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)

    team2 = next(item for item in context.providers if item.provider == SourceSystem.TEAM2)
    assert team2.state == ProviderState.PARTIAL
    assert context.task is not None
    assert context.completeness.status == CompletenessStatus.PARTIAL


@pytest.mark.asyncio
async def test_partial_provider_failure_is_not_erased_by_later_success() -> None:
    providers = create_mock_providers()
    service = ChangeIntelligenceService(
        replace(providers, project_task=FailingTaskActivityProvider())
    )

    context = await service.get_context(REPOSITORY_ID, PULL_REQUEST_NUMBER)

    team2 = next(item for item in context.providers if item.provider == SourceSystem.TEAM2)
    assert team2.state == ProviderState.PARTIAL
    assert "Task activity is unavailable." in (team2.message or "")
    assert context.task is not None
    assert context.completeness.status == CompletenessStatus.PARTIAL
    assert any(
        item.entity_type == "task_activity"
        and item.status == ResolutionStatus.UNAVAILABLE
        for item in context.completeness.unresolved_references
    )
