"""Phase 2 repository discovery tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    NotFoundError,
)
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService
from app.services.repository_service import map_repository_summary

PAT = "github_pat_phase2_test_token_secret"
ORG = "acme-org"


def _repo_payload(repo_id: int = 1, name: str = "alpha") -> dict:
    return {
        "id": repo_id,
        "name": name,
        "full_name": f"{ORG}/{name}",
        "owner": {"login": ORG},
        "description": f"{name} description",
        "html_url": f"https://github.com/{ORG}/{name}",
        "private": False,
        "visibility": "public",
        "default_branch": "main",
        "language": "Python",
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2024-06-01T00:00:00Z",
        "pushed_at": "2024-06-02T00:00:00Z",
        "archived": False,
        "disabled": False,
        "fork": False,
        "stargazers_count": 3,
        "forks_count": 1,
        "clone_url": f"https://github.com/{ORG}/{name}.git",
        "ssh_url": f"git@github.com:{ORG}/{name}.git",
        "open_issues_count": 2,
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
    )
    store = CredentialStore(cfg)
    store.save(
        StoredGitHubConnection(
            organisation=ORG,
            personal_access_token=PAT,
            account_login="octocat",
            organisation_name="Acme Organisation",
            membership_verified=True,
        )
    )
    return cfg


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app.dependency_overrides[settings_dependency] = lambda: settings

    def _github_client() -> GitHubClient:
        service = GitHubIntegrationService(settings)
        return service.build_client()

    app.dependency_overrides[github_client] = _github_client
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_map_repository_handles_missing_optional_fields() -> None:
    mapped = map_repository_summary(
        {
            "id": 99,
            "name": "bare",
            "full_name": "acme-org/bare",
            "owner": {"login": "acme-org"},
            "private": True,
        }
    )
    assert mapped.visibility == "private"
    assert mapped.description is None
    assert mapped.language is None
    assert mapped.updated_at is None


def test_list_repositories_success(client: TestClient) -> None:
    payloads = [_repo_payload(1, "alpha"), _repo_payload(2, "beta")]
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(return_value=(payloads, True)),
    ) as mocked:
        response = client.get("/api/v1/repositories?page=1&per_page=2")

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["page"] == 1
    assert body["per_page"] == 2
    assert body["has_next"] is True
    assert body["items"][0]["name"] == "alpha"
    assert body["items"][0]["visibility"] == "public"
    assert body["items"][1]["full_name"] == f"{ORG}/beta"
    assert PAT not in response.text
    mocked.assert_awaited_once()
    assert mocked.await_args.kwargs["page"] == 1
    assert mocked.await_args.kwargs["per_page"] == 2


def test_list_repositories_empty(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(return_value=([], False)),
    ):
        response = client.get("/api/v1/repositories")

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == []
    assert body["has_next"] is False


def test_list_repositories_pagination_params(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(return_value=([_repo_payload()], False)),
    ) as mocked:
        response = client.get(
            "/api/v1/repositories?page=2&per_page=10&type=private&sort=full_name&direction=asc"
        )

    assert response.status_code == 200
    mocked.assert_awaited_once_with(
        page=2,
        per_page=10,
        type="private",
        sort="full_name",
        direction="asc",
    )


def test_get_repository_detail(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "get_repository",
        new=AsyncMock(return_value=_repo_payload(7, "gamma")),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/gamma")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "gamma"
    assert body["clone_url"] is not None
    assert body["stargazers_count"] == 3
    assert PAT not in response.text


def test_get_repository_not_found(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "get_repository",
        new=AsyncMock(side_effect=NotFoundError("Repository not found.")),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/missing")

    assert response.status_code == 404


def test_list_repositories_missing_connection(tmp_path: Path) -> None:
    key = Fernet.generate_key().decode()
    cfg = Settings(
        credentials_encryption_key=key,
        credentials_file_path=str(tmp_path / "missing.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )
    app.dependency_overrides[settings_dependency] = lambda: cfg
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(cfg).build_client()
    )
    test_client = TestClient(app)
    response = test_client.get("/api/v1/repositories")
    app.dependency_overrides.clear()
    assert response.status_code == 400
    assert response.json()["code"] == "github_not_connected"


def test_list_repositories_invalid_pat(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubAuthError()),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 401


def test_list_repositories_permission_failure(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubPermissionError()),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 403


def test_list_repositories_rate_limit(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubRateLimitError()),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 429


def test_list_repositories_timeout(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubTimeoutError()),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 504


def test_list_repositories_unexpected_payload(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(return_value=([{"name": "broken"}], False)),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 400
    assert response.json()["code"] == "github_unexpected_response"


def test_no_persistent_repository_storage(client: TestClient, settings: Settings) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(return_value=([_repo_payload()], False)),
    ):
        client.get("/api/v1/repositories")

    # Only the encrypted credential file should exist under the test credentials path parent.
    sibling_files = list(settings.credentials_path.parent.glob("*"))
    assert sibling_files == [settings.credentials_path]
    assert b"alpha" not in settings.credentials_path.read_bytes()
    assert PAT.encode() not in settings.credentials_path.read_bytes()
