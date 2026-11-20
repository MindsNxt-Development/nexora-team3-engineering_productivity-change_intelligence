"""Module 3 Phase 3a — GitHub Actions deployment history tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubPermissionError, NotFoundError
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.deployment_service import (
    format_created_range,
    normalize_deployment_status,
)
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_module3_phase3a_deployments_secret"
ORG = "indiacollab"
FRONTEND = "India-collaboration-frontend"
BACKEND = "india-collaboration-backend"


def _run(
    run_id: int,
    *,
    name: str,
    path: str,
    branch: str,
    status: str = "completed",
    conclusion: str | None = "success",
    created: str = "2024-06-05T10:00:00Z",
    updated: str | None = "2024-06-05T10:15:00Z",
    started: str | None = "2024-06-05T10:01:00Z",
    completed: str | None = None,
    sha: str = "a" * 40,
    workflow_id: int = 100,
    run_number: int = 1,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "name": name,
        "path": path,
        "head_branch": branch,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "workflow_id": workflow_id,
        "run_number": run_number,
        "run_attempt": 1,
        "created_at": created,
        "run_started_at": started,
        "updated_at": updated,
        "completed_at": completed,
        "html_url": f"https://github.com/{ORG}/repo/actions/runs/{run_id}",
        "event": "push",
    }


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    key = Fernet.generate_key().decode()
    path = tmp_path / "github_connection.enc"
    cfg = Settings(
        credentials_encryption_key=key,
        credentials_file_path=str(path),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_timeout_seconds=5.0,
        github_api_transient_retries=0,
        deployments_max_pages_per_workflow=2,
        deployments_github_per_page=30,
    )
    CredentialStore(cfg).save(
        StoredGitHubConnection(
            organisation=ORG,
            personal_access_token=PAT,
            account_login="octocat",
            organisation_name="India Collab",
            membership_verified=True,
        )
    )
    return cfg


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app.dependency_overrides[settings_dependency] = lambda: settings
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(settings).build_client()
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def _mock_repo_ok(mock_client: AsyncMock, owner: str, repo: str) -> None:
    mock_client.get_repository = AsyncMock(
        return_value={"id": 1, "full_name": f"{owner}/{repo}", "name": repo}
    )


def test_normalize_deployment_status_mapping() -> None:
    assert normalize_deployment_status(status="completed", conclusion="success") == "success"
    assert normalize_deployment_status(status="completed", conclusion="failure") == "failure"
    assert normalize_deployment_status(status="completed", conclusion="cancelled") == "cancelled"
    assert normalize_deployment_status(status="completed", conclusion="timed_out") == "timed_out"
    assert normalize_deployment_status(status="completed", conclusion="neutral") == "neutral"
    assert normalize_deployment_status(status="completed", conclusion="weird") == "unknown"
    assert normalize_deployment_status(status="in_progress", conclusion=None) == "in_progress"
    assert normalize_deployment_status(status="queued", conclusion=None) == "queued"
    assert normalize_deployment_status(status="waiting", conclusion=None) == "queued"
    assert normalize_deployment_status(status="requested", conclusion=None) == "queued"
    assert normalize_deployment_status(status=None, conclusion=None) == "unknown"


def test_format_created_range_utc_boundaries() -> None:
    start = datetime(2024, 6, 1, tzinfo=timezone.utc)
    end = datetime(2024, 6, 8, tzinfo=timezone.utc)
    assert format_created_range(start, end) == "2024-06-01..2024-06-07"


def test_production_frontend_success(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return (
                [
                    _run(
                        11,
                        name="Deploy Frontend (Production)",
                        path=".github/workflows/production-frontend.yml",
                        branch="main",
                        conclusion="success",
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    monkeypatch.setattr(
        "app.services.github_integration_service.GitHubClient",
        lambda *a, **k: mock,
    )
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "production"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["environment"] == "production"
    assert item["component"] == "frontend"
    assert item["status"] == "success"
    assert item["head_branch"] == "main"
    assert item["event_source"] == "github_actions"
    assert body["metrics"]["deployment_frequency"]["available"] is True
    assert body["metrics"]["deployment_frequency"]["value"] is None
    assert body["metrics"]["lead_time_for_changes"]["available"] is False
    assert body["metrics"]["lead_time_for_changes"]["value"] is None


def test_production_backend_success(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, BACKEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-backend.yml":
            return (
                [
                    _run(
                        21,
                        name="Deploy Backend (Production)",
                        path=".github/workflows/production-backend.yml",
                        branch="main",
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{BACKEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "production"},
    )
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["component"] == "backend"
    assert item["environment"] == "production"
    assert item["status"] == "success"


def test_development_frontend_branch_casing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        assert kwargs.get("branch") in {None, "ICP-dev", "main"}
        if workflow_id == "deploy-frontend.yml":
            assert kwargs["branch"] == "ICP-dev"
            return (
                [
                    _run(
                        31,
                        name="Deploy Frontend (dev)",
                        path=".github/workflows/deploy-frontend.yml",
                        branch="ICP-dev",
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "development"},
    )
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["head_branch"] == "ICP-dev"
    assert item["environment"] == "development"
    assert item["component"] == "frontend"


def test_development_backend_branch_casing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, BACKEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "deploy-backend.yml":
            assert kwargs["branch"] == "ICP-Dev"
            return (
                [
                    _run(
                        41,
                        name="Deploy Backend (dev)",
                        path=".github/workflows/deploy-backend.yml",
                        branch="ICP-Dev",
                    )
                ],
                False,
            )
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{BACKEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "development"},
    )
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["head_branch"] == "ICP-Dev"
    assert item["component"] == "backend"


def test_ci_workflow_never_requested(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, BACKEND)
    requested: list[str] = []

    async def list_runs(owner, repo, workflow_id, **kwargs):
        requested.append(str(workflow_id))
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{BACKEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    assert "ci.yml" not in requested
    assert set(requested) == {"deploy-backend.yml", "production-backend.yml"}


def test_failed_cancelled_in_progress_unknown(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(51, name="Deploy Frontend (Production)", path=".github/workflows/production-frontend.yml", branch="main", conclusion="failure", run_number=1),
                _run(52, name="Deploy Frontend (Production)", path=".github/workflows/production-frontend.yml", branch="main", conclusion="cancelled", run_number=2, created="2024-06-05T11:00:00Z", updated="2024-06-05T11:05:00Z"),
                _run(53, name="Deploy Frontend (Production)", path=".github/workflows/production-frontend.yml", branch="main", status="in_progress", conclusion=None, run_number=3, created="2024-06-05T12:00:00Z", updated="2024-06-05T12:01:00Z"),
                _run(54, name="Deploy Frontend (Production)", path=".github/workflows/production-frontend.yml", branch="main", conclusion="action_required", run_number=4, created="2024-06-05T13:00:00Z", updated="2024-06-05T13:01:00Z"),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "production"},
    )
    assert response.status_code == 200
    statuses = {item["run_id"]: item["status"] for item in response.json()["items"]}
    assert statuses[51] == "failure"
    assert statuses[52] == "cancelled"
    assert statuses[53] == "in_progress"
    assert statuses[54] == "unknown"
    # None of these are successful deployments.
    assert all(item["status"] != "success" for item in response.json()["items"])


def test_actions_permission_denied(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(
        side_effect=GitHubPermissionError(
            "GitHub token lacks repository Actions: Read permission required "
            "to retrieve workflow runs for deployment metrics."
        )
    )
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "github_permission_error"
    assert "Actions: Read" in body["message"]


def test_repository_not_found(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    mock.get_repository = AsyncMock(
        side_effect=NotFoundError("Repository not found or not accessible with this token.")
    )
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 404


def test_workflow_not_found(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        raise NotFoundError(
            "Deployment workflow was not found or Actions are not available "
            "for this repository with this token."
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["completeness"]["workflows_not_found"] >= 1
    assert body["completeness"]["sample_complete"] is False
    assert any("not found" in w.lower() for w in body["warnings"])


def test_empty_deployment_history(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["total_matched"] == 0
    assert body["configured"] is True
    assert body["metrics"]["deployment_frequency"]["value"] is None


def test_pagination_and_request_bounds(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        page = kwargs["page"]
        if workflow_id != "production-frontend.yml":
            return ([], False)
        if page == 1:
            runs = [
                _run(
                    100 + i,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    created=f"2024-06-05T{10 + i:02d}:00:00Z",
                    updated=f"2024-06-05T{10 + i:02d}:10:00Z",
                    run_number=i,
                )
                for i in range(3)
            ]
            return runs, True
        if page == 2:
            return (
                [
                    _run(
                        200,
                        name="Deploy Frontend (Production)",
                        path=".github/workflows/production-frontend.yml",
                        branch="main",
                        created="2024-06-06T10:00:00Z",
                        updated="2024-06-06T10:10:00Z",
                        run_number=99,
                    )
                ],
                True,
            )
        raise AssertionError("Exceeded max pages")

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={
            "from": "2024-06-01",
            "to": "2024-06-08",
            "environment": "production",
            "page": 1,
            "per_page": 2,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["has_next"] is True
    assert body["total_matched"] == 4
    assert body["limits"]["truncated"] is True
    assert body["completeness"]["sample_complete"] is False

    page2 = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={
            "from": "2024-06-01",
            "to": "2024-06-08",
            "environment": "production",
            "page": 2,
            "per_page": 2,
        },
    )
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 2
    assert page2.json()["has_next"] is False


def test_date_range_filtering(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        assert "created" in kwargs
        assert kwargs["created"] == "2024-06-01..2024-06-07"
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    61,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    created="2024-05-31T23:00:00Z",
                    updated="2024-05-31T23:30:00Z",
                    completed="2024-05-31T23:30:00Z",
                ),
                _run(
                    62,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    created="2024-06-05T10:00:00Z",
                    updated="2024-06-05T10:30:00Z",
                    completed="2024-06-05T10:30:00Z",
                ),
                _run(
                    63,
                    name="Deploy Frontend (Production)",
                    path=".github/workflows/production-frontend.yml",
                    branch="main",
                    created="2024-06-08T00:00:00Z",
                    updated="2024-06-08T00:30:00Z",
                    completed="2024-06-08T00:30:00Z",
                ),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "production"},
    )
    assert response.status_code == 200
    ids = [item["run_id"] for item in response.json()["items"]]
    assert ids == [62]


def test_component_and_environment_filters(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)
    requested: list[str] = []

    async def list_runs(owner, repo, workflow_id, **kwargs):
        requested.append(str(workflow_id))
        return (
            [
                _run(
                    71,
                    name="Deploy Frontend (dev)",
                    path=".github/workflows/deploy-frontend.yml",
                    branch="ICP-dev",
                )
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={
            "from": "2024-06-01",
            "to": "2024-06-08",
            "environment": "development",
            "component": "frontend",
        },
    )
    assert response.status_code == 200
    assert requested == ["deploy-frontend.yml"]
    assert response.json()["items"][0]["environment"] == "development"


def test_duplicate_prevention(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)
    duplicate = _run(
        81,
        name="Deploy Frontend (Production)",
        path=".github/workflows/production-frontend.yml",
        branch="main",
    )

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id == "production-frontend.yml":
            return ([duplicate, dict(duplicate)], False)
        return ([], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "production"},
    )
    assert response.status_code == 200
    assert response.json()["total_matched"] == 1


def test_missing_timestamps_preserved(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        payload = _run(
            91,
            name="Deploy Frontend (Production)",
            path=".github/workflows/production-frontend.yml",
            branch="main",
            created=None,  # type: ignore[arg-type]
            updated=None,
            started=None,
        )
        payload["created_at"] = None
        payload["updated_at"] = None
        payload["run_started_at"] = None
        return ([payload], False)

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "production"},
    )
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["created_at"] is None
    assert item["updated_at"] is None
    assert item["run_started_at"] is None
    assert item["completed_at"] is None


def test_unconfigured_repository(client: TestClient) -> None:
    response = client.get(
        "/api/v1/analytics/repositories/acme-org/alpha/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is False
    assert body["items"] == []
    assert "not configured" in (body["configuration_message"] or "").lower()
    assert body["metrics"]["deployment_frequency"]["available"] is False
    assert body["metrics"]["deployment_frequency"]["value"] is None
    assert body["metrics"]["change_failure_rate"]["value"] is None
    assert body["metrics"]["failed_deployment_recovery_time"]["value"] is None


def test_metric_unavailable_never_returns_zero(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)
    mock.list_workflow_runs = AsyncMock(return_value=([], False))
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08"},
    )
    assert response.status_code == 200
    metrics = response.json()["metrics"]
    for key in (
        "deployment_frequency",
        "lead_time_for_changes",
        "change_failure_rate",
        "failed_deployment_recovery_time",
    ):
        assert metrics[key]["value"] is None
        assert metrics[key]["value"] != 0


def test_status_filter(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "production-frontend.yml":
            return ([], False)
        return (
            [
                _run(101, name="Deploy Frontend (Production)", path=".github/workflows/production-frontend.yml", branch="main", conclusion="success"),
                _run(102, name="Deploy Frontend (Production)", path=".github/workflows/production-frontend.yml", branch="main", conclusion="failure", created="2024-06-05T11:00:00Z", updated="2024-06-05T11:10:00Z"),
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "status": "failure"},
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "failure"


def test_wrong_branch_casing_excluded(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Frontend expects ICP-dev; a run with ICP-Dev must not be classified."""
    mock = AsyncMock(spec=GitHubClient)
    _mock_repo_ok(mock, ORG, FRONTEND)

    async def list_runs(owner, repo, workflow_id, **kwargs):
        if workflow_id != "deploy-frontend.yml":
            return ([], False)
        return (
            [
                _run(
                    111,
                    name="Deploy Frontend (dev)",
                    path=".github/workflows/deploy-frontend.yml",
                    branch="ICP-Dev",  # wrong casing for frontend
                )
            ],
            False,
        )

    mock.list_workflow_runs = AsyncMock(side_effect=list_runs)
    app.dependency_overrides[github_client] = lambda: mock

    response = client.get(
        f"/api/v1/analytics/repositories/{ORG}/{FRONTEND}/deployments",
        params={"from": "2024-06-01", "to": "2024-06-08", "environment": "development"},
    )
    assert response.status_code == 200
    assert response.json()["items"] == []
