"""Phase 3 branch and commit tracking tests."""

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
    NotFoundError,
)
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService
from app.services.repository_service import map_branch_summary, map_commit_summary

PAT = "github_pat_phase3_test_token_secret"
ORG = "acme-org"
REPO = "alpha"


def _branch(name: str = "main", protected: bool = False) -> dict:
    return {
        "name": name,
        "commit": {
            "sha": f"abc1234{name}",
            "url": f"https://api.github.com/repos/{ORG}/{REPO}/commits/abc1234{name}",
        },
        "protected": protected,
    }


def _commit(sha: str = "deadbeefcafebabe0123456789abcdef01234567", with_user: bool = True) -> dict:
    payload = {
        "sha": sha,
        "html_url": f"https://github.com/{ORG}/{REPO}/commit/{sha}",
        "commit": {
            "message": "Fix pagination helpers\n\nMore detail here.",
            "author": {
                "name": "Octo Cat",
                "email": "octocat@example.com",
                "date": "2024-06-01T12:00:00Z",
            },
        },
        "author": None,
    }
    if with_user:
        payload["author"] = {
            "login": "octocat",
            "avatar_url": "https://avatars.githubusercontent.com/u/1",
        }
    return payload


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
    CredentialStore(cfg).save(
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
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(settings).build_client()
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_map_branch_and_commit_fields() -> None:
    branch = map_branch_summary(_branch("develop", protected=True))
    assert branch.name == "develop"
    assert branch.protected is True
    assert branch.commit_sha.startswith("abc1234")
    assert branch.commit_url is not None

    commit = map_commit_summary(_commit(with_user=False))
    assert commit.short_sha == commit.sha[:7]
    assert commit.message == "Fix pagination helpers"
    assert commit.author_name == "Octo Cat"
    assert commit.author_email == "octocat@example.com"
    assert commit.author_login is None
    assert commit.author_avatar_url is None


def test_list_branches_success(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(return_value=([_branch("main", True), _branch("feature")], True)),
    ) as mocked:
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/branches?page=1&per_page=2")

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["has_next"] is True
    assert body["items"][0]["name"] == "main"
    assert body["items"][0]["protected"] is True
    assert body["items"][0]["commit_url"] is not None
    assert PAT not in response.text
    mocked.assert_awaited_once_with(ORG, REPO, page=1, per_page=2)


def test_list_branches_empty(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(return_value=([], False)),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/branches")
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_list_branches_pagination(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(return_value=([_branch("page2")], False)),
    ) as mocked:
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/branches?page=2&per_page=5")
    assert response.status_code == 200
    mocked.assert_awaited_once_with(ORG, REPO, page=2, per_page=5)


def test_list_commits_success(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_commits",
        new=AsyncMock(return_value=([_commit(), _commit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")], True)),
    ) as mocked:
        response = client.get(
            f"/api/v1/repositories/{ORG}/{REPO}/commits?sha=main&page=1&per_page=2"
        )

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["has_next"] is True
    assert body["items"][0]["short_sha"] == body["items"][0]["sha"][:7]
    assert body["items"][0]["author_login"] == "octocat"
    assert PAT not in response.text
    mocked.assert_awaited_once_with(ORG, REPO, sha="main", page=1, per_page=2)


def test_list_commits_empty(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_commits",
        new=AsyncMock(return_value=([], False)),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/commits?sha=main")
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_list_commits_missing_sha(client: TestClient) -> None:
    response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/commits")
    assert response.status_code == 422


def test_list_commits_invalid_branch(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_commits",
        new=AsyncMock(side_effect=NotFoundError("Branch or commit reference was not found.")),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/commits?sha=missing")
    assert response.status_code == 404


def test_list_branches_invalid_repository(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(side_effect=NotFoundError("Repository not found.")),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/missing/branches")
    assert response.status_code == 404


def test_list_branches_disconnected(tmp_path: Path) -> None:
    cfg = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "missing.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )
    app.dependency_overrides[settings_dependency] = lambda: cfg
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(cfg).build_client()
    )
    response = TestClient(app).get(f"/api/v1/repositories/{ORG}/{REPO}/branches")
    app.dependency_overrides.clear()
    assert response.status_code == 400
    assert response.json()["code"] == "github_not_connected"


def test_list_branches_permission_and_rate_limit(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(side_effect=GitHubPermissionError()),
    ):
        assert client.get(f"/api/v1/repositories/{ORG}/{REPO}/branches").status_code == 403

    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(side_effect=GitHubRateLimitError()),
    ):
        assert client.get(f"/api/v1/repositories/{ORG}/{REPO}/branches").status_code == 429


def test_list_commits_auth_error(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_commits",
        new=AsyncMock(side_effect=GitHubAuthError()),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/commits?sha=main")
    assert response.status_code == 401
    assert PAT not in response.text


def test_no_branch_commit_persistence(client: TestClient, settings: Settings) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(return_value=([_branch()], False)),
    ):
        client.get(f"/api/v1/repositories/{ORG}/{REPO}/branches")

    files = list(settings.credentials_path.parent.glob("*"))
    assert files == [settings.credentials_path]
    raw = settings.credentials_path.read_bytes()
    assert b"main" not in raw
    assert PAT.encode() not in raw
