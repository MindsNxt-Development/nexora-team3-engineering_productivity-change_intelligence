"""Focused tests for Nexora Demo Technologies mock identity and consume task."""

from __future__ import annotations

import pytest

from app.change_intelligence.providers.e2e_checkout_fixture import (
    CONSUME_INVENTORY_TASK_ID,
    GITHUB_EMPLOYEE_IDENTITY_LINKS,
    NEXORA_DEMO_BACKEND_TEAM_ID,
    NEXORA_DEMO_DEPARTMENT,
    NEXORA_DEMO_ORGANIZATION_ID,
    ORGANIZATION_ID,
    PROJECT_ID,
    SRUSHTI_EMPLOYEE_ID,
    SRUSHTI_GITHUB_LOGIN,
    SRUSHTI_ROLE,
    TASK_B_ID,
    TASK_CREATOR_ID,
    TASK_ID,
    build_checkout_source_records,
    create_e2e_checkout_providers,
)
from app.change_intelligence.providers.hybrid_mapping import (
    HybridMappedProjectTaskProvider,
    parse_hybrid_pr_task_mapping,
)
from app.change_intelligence.schemas.context import ResolutionStatus


@pytest.mark.asyncio
async def test_nexora_demo_organization_team_and_employee_are_present() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)

    orgs = await providers.organization.list_organizations()
    org_ids = {item.organization_id for item in orgs}
    assert ORGANIZATION_ID in org_ids
    assert NEXORA_DEMO_ORGANIZATION_ID in org_ids
    nexora = await providers.organization.get_organization(NEXORA_DEMO_ORGANIZATION_ID)
    assert nexora is not None
    assert nexora.organization_id is not ORGANIZATION_ID
    assert nexora.name == "Nexora Demo Technologies"

    teams = await providers.organization.list_teams(ORGANIZATION_ID)
    assert any(team.team_id == NEXORA_DEMO_BACKEND_TEAM_ID for team in teams)
    backend = next(team for team in teams if team.team_id == NEXORA_DEMO_BACKEND_TEAM_ID)
    assert backend.name == "Backend Engineering"
    assert NEXORA_DEMO_DEPARTMENT == "Engineering"

    employee = await providers.organization.get_employee(SRUSHTI_EMPLOYEE_ID)
    assert employee is not None
    assert employee.display_name == "Srushti"
    assert employee.organization_id == ORGANIZATION_ID
    assert NEXORA_DEMO_BACKEND_TEAM_ID in employee.team_ids
    assert SRUSHTI_ROLE == "Python Backend Engineer"


def test_explicit_github_identity_link_is_configuration_owned() -> None:
    records = build_checkout_source_records()
    assert records.github_employee_identity_links == GITHUB_EMPLOYEE_IDENTITY_LINKS
    assert (
        records.github_employee_identity_links[SRUSHTI_GITHUB_LOGIN] == SRUSHTI_EMPLOYEE_ID
    )
    assert SRUSHTI_GITHUB_LOGIN == "Nishty-00"

    providers = create_e2e_checkout_providers(records=records)
    sources = providers.organization
    assert sources.resolve_employee_for_github_login("Nishty-00") == SRUSHTI_EMPLOYEE_ID
    assert sources.resolve_employee_for_github_login("unknown-login") is None


@pytest.mark.asyncio
async def test_consume_inventory_task_added_without_replacing_existing_tasks() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)

    tasks = await providers.project_task.list_tasks(PROJECT_ID)
    task_ids = {task.task_id for task in tasks}
    assert TASK_ID in task_ids
    assert TASK_B_ID in task_ids
    assert CONSUME_INVENTORY_TASK_ID in task_ids

    consume = await providers.project_task.get_task(CONSUME_INVENTORY_TASK_ID)
    assert consume is not None
    assert consume.project_id == PROJECT_ID
    assert consume.title == "Consume reserved inventory after successful payment"
    assert consume.assignee_employee_id == SRUSHTI_EMPLOYEE_ID
    assert consume.created_by_employee_id == TASK_CREATOR_ID
    assert consume.assignee_employee_id != consume.created_by_employee_id
    assert (
        "Successful payment consumes reserved inventory for every order line."
        in consume.acceptance_criteria
    )
    assert "Failed payment releases all reservations." in consume.acceptance_criteria
    assert (
        "Partial inventory consumption failures roll back the transaction."
        in consume.acceptance_criteria
    )
    assert (
        "The order is marked PAID only after successful inventory consumption."
        in consume.acceptance_criteria
    )


@pytest.mark.asyncio
async def test_hybrid_map_associates_demo_pr_one_to_consume_task() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)
    mapping = parse_hybrid_pr_task_mapping(
        f'{{"Nishty-00/nexora-change-intelligence-demo#1":"{CONSUME_INVENTORY_TASK_ID}"}}'
    )
    hybrid_tasks = HybridMappedProjectTaskProvider(providers.project_task, mapping)

    resolved = await hybrid_tasks.resolve_task_for_pull_request(
        "github:repository:Nishty-00/nexora-change-intelligence-demo",
        1,
    )
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.source_id == CONSUME_INVENTORY_TASK_ID
    assert resolved.value is not None
    assert resolved.value.assignee_employee_id == SRUSHTI_EMPLOYEE_ID
    assert "explicit" in (resolved.message or "").lower()

    unmapped = await hybrid_tasks.resolve_task_for_pull_request(
        "github:repository:Nishty-00/nexora-change-intelligence-demo",
        2,
    )
    assert unmapped.status == ResolutionStatus.MISSING
