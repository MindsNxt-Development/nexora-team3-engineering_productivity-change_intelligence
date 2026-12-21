"""The POC dashboard copies acceptance-pipeline output. It does not rescore it."""

from __future__ import annotations

import pytest

from app.change_intelligence.providers.e2e_checkout_fixture import (
    EMPLOYEE_B_PULL_REQUEST_NUMBER,
    FAILED_CHECK_PULL_REQUEST_NUMBER,
    MISSING_IMPORT,
    PULL_REQUEST_NUMBER,
    UNMAPPED_PULL_REQUEST_NUMBER,
    build_checkout_source_records,
)
from app.change_intelligence.services.poc_dashboard import (
    build_poc_dashboard,
    clear_poc_dashboard_cache,
)


@pytest.fixture(autouse=True)
def _clear_dashboard_cache() -> None:
    clear_poc_dashboard_cache()
    yield
    clear_poc_dashboard_cache()


@pytest.mark.asyncio
async def test_poc_dashboard_lists_checkout_pull_requests_with_pipeline_decisions() -> None:
    records = build_checkout_source_records()
    # Every PR analysed: the direct build runs Modules 1–12 for each one.
    dashboard = await build_poc_dashboard()
    by_number = {row.pull_request_number: row for row in dashboard.pull_requests}

    assert set(by_number) == set(records.pull_requests)
    assert dashboard.data_source.startswith("Shopcore mock source records")
    assert dashboard.data_mode == "mock"
    assert dashboard.source_provenance is not None
    assert dashboard.source_provenance.github_live_ready is False
    heads = {row.head_revision for row in dashboard.pull_requests}
    assert len(heads) == len(dashboard.pull_requests)
    for number, row in by_number.items():
        assert row.head_revision == records.pull_requests[number].head_revision
        assert row.base_revision == records.base_revision
        assert row.title == records.pull_requests[number].title

    mapped = by_number[PULL_REQUEST_NUMBER]
    task = records.tasks[records.pull_request_tasks[PULL_REQUEST_NUMBER]]
    assignee = records.employees[task.assignee_employee_id]
    team = next(item for item in records.teams if item.team_id == assignee.team_ids[0])
    assert mapped.organization_name == records.organization.name
    assert mapped.project_name == records.projects[task.project_id].name
    assert mapped.employee_name == assignee.display_name
    assert (mapped.team_id, mapped.team_name) == (team.team_id, team.name)
    assert mapped.task_title == task.title
    assert mapped.readiness_status == mapped.readiness.status
    assert mapped.risk.available is True
    assert mapped.risk.score is not None
    assert mapped.task.explicit_mapping is True
    assert mapped.files_changed == len(
        {
            path
            for path in set(records.revisions[records.base_revision])
            | set(records.revisions[mapped.head_revision])
            if records.revisions[records.base_revision].get(path)
            != records.revisions[mapped.head_revision].get(path)
        }
    )
    assert mapped.impact.available is True
    assert mapped.tests
    assert all(check.source_url and check.workflow_name for check in mapped.validation.checks)

    unmapped = by_number[UNMAPPED_PULL_REQUEST_NUMBER]
    assert unmapped.organization_name is None
    assert unmapped.team_name is None
    assert unmapped.project_name is None
    assert unmapped.employee_name is None
    assert unmapped.task.explicit_mapping is False
    assert unmapped.readiness_status == "insufficient_evidence"

    failed = by_number[FAILED_CHECK_PULL_REQUEST_NUMBER]
    assert failed.employee_name == assignee.display_name
    assert failed.readiness_status == "not_ready"
    assert failed.readiness.blockers
    assert any(item.label == MISSING_IMPORT for item in failed.impact.unresolved)
    assert not any(item.label == MISSING_IMPORT for item in mapped.impact.unresolved)

    other = by_number[EMPLOYEE_B_PULL_REQUEST_NUMBER]
    other_task = records.tasks[records.pull_request_tasks[EMPLOYEE_B_PULL_REQUEST_NUMBER]]
    assert other.employee_name == records.employees[other_task.assignee_employee_id].display_name
    assert other.employee_name != mapped.employee_name
    assert other.team_name == mapped.team_name
    assert other.organization_name == mapped.organization_name
