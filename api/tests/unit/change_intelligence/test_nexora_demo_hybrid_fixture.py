"""Focused tests for Nexora Demo Technologies mock identity (shared hybrid identity)."""

from __future__ import annotations

import pytest

from app.change_intelligence.providers.e2e_checkout_fixture import (
    CART_AVAILABILITY_TASK_ID,
    CART_MANAGEMENT_TASK_ID,
    CATALOG_PULL_REQUEST_NUMBERS,
    EMPLOYEE_B_PULL_REQUEST_NUMBER,
    FAILED_CHECK_PULL_REQUEST_NUMBER,
    GITHUB_EMPLOYEE_IDENTITY_LINKS,
    LIBRARY_PROJECT_ID,
    LIBRARY_REPOSITORY_ID,
    LIBRARY_TASK_ID,
    NEXORA_DEMO_BACKEND_TEAM_ID,
    NEXORA_DEMO_DEPARTMENT,
    NEXORA_DEMO_ORGANIZATION_ID,
    ORGANIZATION_ID,
    PROJECT_ID,
    PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    SRUSHTI_EMPLOYEE_ID,
    SRUSHTI_GITHUB_LOGIN,
    SRUSHTI_ROLE,
    TASK_B_ID,
    TASK_CREATOR_ID,
    TASK_ID,
    UNMAPPED_PULL_REQUEST_NUMBER,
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
async def test_shopcore_checkout_tasks_remain_without_retired_demo_pr_tasks() -> None:
    """Shopcore POC tasks stay; retired demo PR #1/#2 task fixtures are gone."""
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)

    tasks = await providers.project_task.list_tasks(PROJECT_ID)
    task_ids = {task.task_id for task in tasks}
    assert TASK_ID in task_ids
    assert TASK_B_ID in task_ids
    assert CART_MANAGEMENT_TASK_ID in task_ids
    assert CART_AVAILABILITY_TASK_ID in task_ids
    assert "team2:task:consume-reserved-inventory-after-payment" not in task_ids
    assert "team2:task:improve-order-payment-status" not in task_ids


@pytest.mark.asyncio
async def test_cart_management_task_is_cart_specific_and_assigned_to_srushti() -> None:
    """POC e2e Team 2 cart task describes cart work (not wishlist) for live PR #3 demos."""
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)

    task = await providers.project_task.get_task(CART_MANAGEMENT_TASK_ID)
    assert task is not None
    assert task.task_id == CART_MANAGEMENT_TASK_ID
    assert task.project_id == PROJECT_ID
    assert task.title == "Improve cart management experience"
    assert task.assignee_employee_id == SRUSHTI_EMPLOYEE_ID
    assert task.created_by_employee_id == TASK_CREATOR_ID
    assert REPOSITORY_ID in task.repository_ids

    description = (task.description or "").lower()
    assert "cart" in description
    assert "wishlist" not in description
    assert "saved product" not in description

    criteria_blob = " ".join(task.acceptance_criteria).lower()
    assert "wishlist" not in criteria_blob
    for required in (
        "add active products",
        "update product quantities",
        "remove products",
        "cart totals",
        "invalid product or quantity",
        "remain consistent",
        "unit and integration tests",
    ):
        assert required in criteria_blob

    assignee = await providers.organization.get_employee(SRUSHTI_EMPLOYEE_ID)
    creator = await providers.organization.get_employee(TASK_CREATOR_ID)
    assert assignee is not None and assignee.display_name == "Srushti"
    assert creator is not None and creator.display_name == "Ravi Menon"

    project = await providers.project_task.get_project(PROJECT_ID)
    assert project is not None
    assert project.name == "Shopcore Commerce"

    activities = await providers.project_task.list_task_activity(CART_MANAGEMENT_TASK_ID)
    assert any(
        activity.activity_id == "team2:activity:cart-management-assigned"
        for activity in activities
    )


def test_shopcore_pull_request_task_map_unchanged_for_pr_88_through_91() -> None:
    """Cart task is hybrid-mapped only; Shopcore PR 88–91 associations stay as before."""
    records = build_checkout_source_records()
    assert set(CATALOG_PULL_REQUEST_NUMBERS) == {
        PULL_REQUEST_NUMBER,
        UNMAPPED_PULL_REQUEST_NUMBER,
        FAILED_CHECK_PULL_REQUEST_NUMBER,
        EMPLOYEE_B_PULL_REQUEST_NUMBER,
    }
    assert records.pull_request_tasks == {
        PULL_REQUEST_NUMBER: TASK_ID,
        FAILED_CHECK_PULL_REQUEST_NUMBER: TASK_ID,
        EMPLOYEE_B_PULL_REQUEST_NUMBER: TASK_B_ID,
    }
    assert UNMAPPED_PULL_REQUEST_NUMBER not in records.pull_request_tasks
    assert CART_MANAGEMENT_TASK_ID not in records.pull_request_tasks.values()
    assert CART_AVAILABILITY_TASK_ID not in records.pull_request_tasks.values()
    assert LIBRARY_TASK_ID not in records.pull_request_tasks.values()
    assert 1 not in records.pull_requests
    assert 2 not in records.pull_requests
    assert 3 not in records.pull_request_tasks
    assert 4 not in records.pull_request_tasks


@pytest.mark.asyncio
async def test_cart_availability_task_loads_with_seven_acceptance_criteria() -> None:
    """POC e2e Team 2 availability task for live hybrid demo PR #4."""
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)

    task = await providers.project_task.get_task(CART_AVAILABILITY_TASK_ID)
    assert task is not None
    assert task.task_id == CART_AVAILABILITY_TASK_ID
    assert task.project_id == PROJECT_ID
    assert task.title == "Improve Cart Management and Product Availability"
    assert task.assignee_employee_id == SRUSHTI_EMPLOYEE_ID
    assert task.created_by_employee_id == TASK_CREATOR_ID
    assert REPOSITORY_ID in task.repository_ids

    description = (task.description or "").lower()
    assert "availability" in description
    assert "catalogue" in description or "catalog" in description
    assert "inventory" in description
    assert "wishlist" not in description

    assert len(task.acceptance_criteria) == 7
    criteria_blob = " ".join(task.acceptance_criteria).lower()
    for required in (
        "availability status of each product",
        "inactive or unavailable",
        "no longer available for purchase",
        "cart totals are recalculated",
        "validated against current available inventory",
        "remains consistent when product availability changes",
        "unit and integration tests cover product availability",
    ):
        assert required in criteria_blob

    activities = await providers.project_task.list_task_activity(CART_AVAILABILITY_TASK_ID)
    assert any(
        activity.activity_id == "team2:activity:cart-availability-assigned"
        for activity in activities
    )


@pytest.mark.asyncio
async def test_hybrid_map_resolves_live_demo_pr_3_to_cart_management_task() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)
    mapping = parse_hybrid_pr_task_mapping(
        '{"Nishty-00/nexora-change-intelligence-demo#3":'
        f'"{CART_MANAGEMENT_TASK_ID}",'
        '"Nishty-00/nexora-change-intelligence-demo#4":'
        f'"{CART_AVAILABILITY_TASK_ID}"}}'
    )
    hybrid_team2 = HybridMappedProjectTaskProvider(providers.project_task, mapping)
    live_repo_id = "github:repository:Nishty-00/nexora-change-intelligence-demo"

    resolved = await hybrid_team2.resolve_task_for_pull_request(live_repo_id, 3)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.source_id == CART_MANAGEMENT_TASK_ID
    assert resolved.value is not None
    assert resolved.value.task_id == CART_MANAGEMENT_TASK_ID
    assert resolved.value.title == "Improve cart management experience"


@pytest.mark.asyncio
async def test_hybrid_map_resolves_live_demo_pr_4_to_cart_availability_task() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)
    mapping = parse_hybrid_pr_task_mapping(
        '{"Nishty-00/nexora-change-intelligence-demo#3":'
        f'"{CART_MANAGEMENT_TASK_ID}",'
        '"Nishty-00/nexora-change-intelligence-demo#4":'
        f'"{CART_AVAILABILITY_TASK_ID}"}}'
    )
    hybrid_team2 = HybridMappedProjectTaskProvider(providers.project_task, mapping)
    live_repo_id = "github:repository:Nishty-00/nexora-change-intelligence-demo"

    resolved = await hybrid_team2.resolve_task_for_pull_request(live_repo_id, 4)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.source_id == CART_AVAILABILITY_TASK_ID
    assert resolved.value is not None
    assert resolved.value.task_id == CART_AVAILABILITY_TASK_ID
    assert resolved.value.title == "Improve Cart Management and Product Availability"


@pytest.mark.asyncio
async def test_live_demo_pr_3_remains_missing_without_hybrid_map() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)
    hybrid_team2 = HybridMappedProjectTaskProvider(
        providers.project_task,
        parse_hybrid_pr_task_mapping("{}"),
    )
    live_repo_id = "github:repository:Nishty-00/nexora-change-intelligence-demo"

    missing = await hybrid_team2.resolve_task_for_pull_request(live_repo_id, 3)
    assert missing.status == ResolutionStatus.MISSING
    assert missing.value is None


_LIBRARY_HYBRID_MAP = (
    '{"Nishty-00/library-manament-demo#1":'
    f'"{LIBRARY_TASK_ID}",'
    '"Nishty-00/library-manament-demo#2":'
    f'"{LIBRARY_TASK_ID}"}}'
)
_LIBRARY_LIVE_REPO_ID = "github:repository:Nishty-00/library-manament-demo"


@pytest.mark.asyncio
async def test_library_management_task_is_available_with_four_acceptance_criteria() -> None:
    """Library borrowing-limits task is the shared Team 2 fixture for live PRs #1 and #2."""
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)

    task = await providers.project_task.get_task(LIBRARY_TASK_ID)
    assert task is not None
    assert task.task_id == "team2:task:enforce-member-borrowing-limits"
    assert task.project_id == LIBRARY_PROJECT_ID
    assert task.title == "Enforce Member Borrowing Limits"
    assert task.description == (
        "Implement borrowing limits so that members cannot borrow more than "
        "three books simultaneously."
    )
    assert task.assignee_employee_id == SRUSHTI_EMPLOYEE_ID
    assert task.created_by_employee_id == TASK_CREATOR_ID
    assert LIBRARY_REPOSITORY_ID in task.repository_ids
    assert task.acceptance_criteria == [
        "A member can borrow a maximum of 3 active books.",
        "Borrowing a fourth book must be rejected.",
        "Returning a book should restore borrowing capacity.",
        "Inactive members must not borrow books.",
    ]

    project = await providers.project_task.get_project(LIBRARY_PROJECT_ID)
    assert project is not None
    assert project.name == "Library Management"

    library_tasks = await providers.project_task.list_tasks(LIBRARY_PROJECT_ID)
    assert [item.task_id for item in library_tasks] == [LIBRARY_TASK_ID]

    shopcore_tasks = await providers.project_task.list_tasks(PROJECT_ID)
    shopcore_ids = {item.task_id for item in shopcore_tasks}
    assert TASK_ID in shopcore_ids
    assert TASK_B_ID in shopcore_ids
    assert CART_MANAGEMENT_TASK_ID in shopcore_ids
    assert CART_AVAILABILITY_TASK_ID in shopcore_ids
    assert LIBRARY_TASK_ID not in shopcore_ids

    activities = await providers.project_task.list_task_activity(LIBRARY_TASK_ID)
    assert any(
        activity.activity_id == "team2:activity:library-borrowing-limits-assigned"
        for activity in activities
    )


@pytest.mark.asyncio
async def test_hybrid_map_resolves_live_library_pr_1_and_pr_2_to_same_task() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)
    mapping = parse_hybrid_pr_task_mapping(_LIBRARY_HYBRID_MAP)
    hybrid_team2 = HybridMappedProjectTaskProvider(providers.project_task, mapping)

    for pull_request_number in (1, 2):
        resolved = await hybrid_team2.resolve_task_for_pull_request(
            _LIBRARY_LIVE_REPO_ID, pull_request_number
        )
        assert resolved.status == ResolutionStatus.RESOLVED
        assert resolved.source_id == LIBRARY_TASK_ID
        assert resolved.value is not None
        assert resolved.value.task_id == LIBRARY_TASK_ID
        assert resolved.value.title == "Enforce Member Borrowing Limits"
        assert len(resolved.value.acceptance_criteria) == 4


@pytest.mark.asyncio
async def test_live_library_prs_remain_missing_without_hybrid_map() -> None:
    records = build_checkout_source_records()
    providers = create_e2e_checkout_providers(records=records)
    hybrid_team2 = HybridMappedProjectTaskProvider(
        providers.project_task,
        parse_hybrid_pr_task_mapping("{}"),
    )

    for pull_request_number in (1, 2):
        missing = await hybrid_team2.resolve_task_for_pull_request(
            _LIBRARY_LIVE_REPO_ID, pull_request_number
        )
        assert missing.status == ResolutionStatus.MISSING
        assert missing.value is None


def test_library_hybrid_map_preserves_unrelated_demo_mappings() -> None:
    mapping = parse_hybrid_pr_task_mapping(
        "{"
        '"Nishty-00/library-manament-demo#1":'
        f'"{LIBRARY_TASK_ID}",'
        '"Nishty-00/library-manament-demo#2":'
        f'"{LIBRARY_TASK_ID}",'
        '"Nishty-00/nexora-change-intelligence-demo#3":'
        f'"{CART_MANAGEMENT_TASK_ID}",'
        '"Nishty-00/nexora-change-intelligence-demo#4":'
        f'"{CART_AVAILABILITY_TASK_ID}"'
        "}"
    )
    library_one = mapping.lookup(_LIBRARY_LIVE_REPO_ID, 1)
    library_two = mapping.lookup(_LIBRARY_LIVE_REPO_ID, 2)
    cart = mapping.lookup(
        "github:repository:Nishty-00/nexora-change-intelligence-demo", 3
    )
    availability = mapping.lookup(
        "github:repository:Nishty-00/nexora-change-intelligence-demo", 4
    )
    assert library_one is not None and library_one.task_ids == (LIBRARY_TASK_ID,)
    assert library_two is not None and library_two.task_ids == (LIBRARY_TASK_ID,)
    assert cart is not None and cart.task_ids == (CART_MANAGEMENT_TASK_ID,)
    assert availability is not None and availability.task_ids == (
        CART_AVAILABILITY_TASK_ID,
    )
