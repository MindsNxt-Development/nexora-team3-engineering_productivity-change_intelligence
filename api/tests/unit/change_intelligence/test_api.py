from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.change_intelligence.api.dependencies import (
    get_change_intelligence_providers,
    get_mapping_review_store,
    reset_mapping_review_store_for_tests,
)
from app.change_intelligence.providers import create_mock_providers
from app.change_intelligence.providers.errors import ProviderUnavailableError
from app.change_intelligence.providers.mock import MockOrganizationProvider
from app.change_intelligence.schemas.context import SourceSystem
from app.core.config import get_settings
from app.main import app


@pytest.fixture
def api_client(monkeypatch: pytest.MonkeyPatch):
    # Isolate from ambient CI_DATABASE_URL so provider/API contract tests stay on memory.
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "memory")
    monkeypatch.delenv("CI_DATABASE_URL", raising=False)
    get_settings.cache_clear()
    store = reset_mapping_review_store_for_tests()
    app.dependency_overrides[get_change_intelligence_providers] = create_mock_providers
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    client = TestClient(app)
    try:
        yield client
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()
        get_settings.cache_clear()


def test_ci_api_exposes_read_only_source_and_context_contracts(api_client: TestClient) -> None:
    client = api_client
    health = client.get("/api/v1/change-intelligence/health")
    organizations = client.get("/api/v1/change-intelligence/organizations")
    employees = client.get("/api/v1/change-intelligence/employees")
    projects = client.get("/api/v1/change-intelligence/projects")
    tasks = client.get("/api/v1/change-intelligence/tasks")
    repositories = client.get("/api/v1/change-intelligence/repositories")
    pull_requests = client.get("/api/v1/change-intelligence/pull-requests")
    context = client.get(
        "/api/v1/change-intelligence/contexts/"
        "github%3Arepository%3Aci-fixture/pull-requests/42"
    )

    assert health.status_code == 200
    assert str(health.json()["phase"]).split(".")[0] in {"3", "4"}
    assert health.json()["mapping_store_backend"] in {"memory", "postgresql"}
    assert health.json()["mapping_review"] == "enabled"
    assert health.json()["mapping_projection"] == "enabled"
    if health.json()["mapping_store_backend"] == "memory":
        assert health.json()["durable_persistence"] == "disabled"
        assert health.json()["persistence"] == "in_memory_dev"
    assert len(organizations.json()) == 1
    assert len(employees.json()) == 4
    assert len(projects.json()) == 1
    assert len(tasks.json()) == 8
    assert len(repositories.json()) == 2
    assert len(pull_requests.json()) == 16
    assert context.status_code == 200
    body = context.json()
    assert body["completeness"]["status"] == "partial"
    assert body["task_assignee"]["employee_id"] != body["task_creator"]["employee_id"]
    # Phase 1 response keys remain present; Phase 2 adds normalized relations.
    assert {
        "schema_version",
        "requested_at",
        "organization",
        "project",
        "task",
        "task_activity",
        "task_assignee",
        "task_creator",
        "repository",
        "pull_request",
        "base_branch",
        "head_branch",
        "commits",
        "changed_files",
        "providers",
        "completeness",
        "mapping_projections",
    } <= body.keys()
    assert body["task_association"]["status"] == "resolved"
    assert len(body["related_pull_requests"]) == 2
    assert isinstance(body["mapping_projections"], list)
    assert body["mapping_projections"]
    missing = client.get(
        "/api/v1/change-intelligence/contexts/"
        "github%3Arepository%3Aci-fixture/pull-requests/404"
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "ci_context_not_found"


class FailingOrganizationProvider(MockOrganizationProvider):
    async def list_employees(self, organization_id: str | None = None):
        raise ProviderUnavailableError(SourceSystem.TEAM1, "Team 1 is unavailable.")


def test_ci_api_returns_explicit_provider_failure_and_supports_dependency_override(
    api_client: TestClient,
) -> None:
    providers = create_mock_providers()
    app.dependency_overrides[get_change_intelligence_providers] = lambda: replace(
        providers, organization=FailingOrganizationProvider()
    )
    response = api_client.get("/api/v1/change-intelligence/employees")
    assert response.status_code == 503
    assert response.json() == {
        "code": "ci_provider_unavailable",
        "message": "Team 1 is unavailable.",
        "provider": "team1",
    }
