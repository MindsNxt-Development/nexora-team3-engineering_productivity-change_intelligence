from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.change_intelligence.providers import (
    OrganizationProvider,
    ProjectTaskProvider,
    PullRequestProvider,
    RepositorySnapshotProvider,
    create_mock_providers,
)
from app.change_intelligence.providers.mock import (
    AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    ASSIGNEE_EMPLOYEE_ID,
    CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER,
    CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER,
    HISTORICAL_EMPLOYEE_ID,
    MISSING_EMPLOYEE_PULL_REQUEST_NUMBER,
    MISSING_REFERENCE_PULL_REQUEST_NUMBER,
    ORGANIZATION_ID,
    PROJECT_ID,
    PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    TASK_ID,
)
from app.change_intelligence.schemas.context import (
    OrganizationContext,
    ResolutionStatus,
    SourceSystem,
    TaskReferenceLocation,
)


@pytest.mark.asyncio
async def test_mock_providers_implement_contracts_and_keep_stable_source_ids() -> None:
    first = create_mock_providers()
    second = create_mock_providers()

    assert isinstance(first.organization, OrganizationProvider)
    assert isinstance(first.project_task, ProjectTaskProvider)
    assert isinstance(first.pull_request, PullRequestProvider)
    assert isinstance(first.repository_snapshot, RepositorySnapshotProvider)

    assert (await first.organization.list_organizations())[0].organization_id == ORGANIZATION_ID
    assert (await second.organization.list_organizations())[0].organization_id == ORGANIZATION_ID
    assert (await first.project_task.list_projects())[0].project_id == PROJECT_ID
    assert (await first.project_task.list_tasks())[0].task_id == TASK_ID
    assert (await first.organization.list_employees())[0].employee_id == ASSIGNEE_EMPLOYEE_ID
    resolution = await first.project_task.resolve_task_for_pull_request(
        REPOSITORY_ID, PULL_REQUEST_NUMBER
    )
    assert resolution.status == ResolutionStatus.RESOLVED
    assert resolution.source_id == TASK_ID
    activity = await first.project_task.list_task_activity(TASK_ID)
    assert activity[0].task_id == TASK_ID
    assert len(await first.project_task.list_tasks()) == 8
    assert len(await first.pull_request.list_repositories()) == 2
    assert len(await first.pull_request.list_pull_requests()) == 16
    assert {
        PULL_REQUEST_NUMBER,
        MISSING_REFERENCE_PULL_REQUEST_NUMBER,
        CONFLICTING_REFERENCE_PULL_REQUEST_NUMBER,
        MISSING_EMPLOYEE_PULL_REQUEST_NUMBER,
        CONFLICTING_ASSIGNMENT_PULL_REQUEST_NUMBER,
        AMBIGUOUS_REFERENCE_PULL_REQUEST_NUMBER,
    } <= {
        pr.number for pr in await first.pull_request.list_pull_requests()
    }
    assert HISTORICAL_EMPLOYEE_ID != ASSIGNEE_EMPLOYEE_ID
    branch_bundle = await first.pull_request.get_pull_request_bundle(
        "github:repository:ci-fixture-second", 7
    )
    assert branch_bundle is not None
    assert branch_bundle.head.task_references[0].location == TaskReferenceLocation.BRANCH_METADATA


def test_ci_schema_validates_source_owned_ids_and_rejects_extra_fields() -> None:
    organization = OrganizationContext(
        organization_id="team1:org:sample",
        name="Sample",
    )
    assert organization.source == SourceSystem.TEAM1

    with pytest.raises(ValidationError):
        OrganizationContext(organization_id="", name="Sample")

    with pytest.raises(ValidationError):
        OrganizationContext(organization_id="team1:org:sample", name="Sample", dora_score=1)

    with pytest.raises(ValidationError):
        OrganizationContext(
            organization_id="team1:org:sample",
            name="Sample",
            source=SourceSystem.TEAM2,
        )
