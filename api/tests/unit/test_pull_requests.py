"""Phase 4 pull request, changed-file and review tracking tests."""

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
from app.services.repository_service import (
    map_changed_file,
    map_pull_request_detail,
    map_pull_request_summary,
    map_review_summary,
)

PAT = "github_pat_phase4_test_token_secret"
ORG = "acme-org"
REPO = "alpha"


def _pull(
    number: int = 7,
    *,
    state: str = "open",
    draft: bool = False,
    with_user: bool = True,
    body: str | None = "Adds tracking for pull requests.",
) -> dict:
    payload: dict = {
        "number": number,
        "title": f"Pull request {number}",
        "body": body,
        "state": state,
        "draft": draft,
        "user": None,
        "created_at": "2024-06-01T12:00:00Z",
        "updated_at": "2024-06-02T12:00:00Z",
        "closed_at": "2024-06-03T12:00:00Z" if state == "closed" else None,
        "merged_at": "2024-06-03T13:00:00Z" if state == "closed" and not draft else None,
        "html_url": f"https://github.com/{ORG}/{REPO}/pull/{number}",
        "base": {
            "ref": "main",
            "sha": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        },
        "head": {
            "ref": "feature/pr",
            "sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        },
    }
    if with_user:
        payload["user"] = {
            "login": "octocat",
            "avatar_url": "https://avatars.githubusercontent.com/u/1",
        }
    return payload


def _pull_detail(number: int = 7) -> dict:
    payload = _pull(number)
    payload.update(
        {
            "merged": False,
            "mergeable": True,
            "comments": 2,
            "review_comments": 1,
            "commits": 3,
            "additions": 10,
            "deletions": 4,
            "changed_files": 2,
        }
    )
    return payload


def _file(
    filename: str = "api/app/main.py",
    *,
    status: str = "modified",
    patch: str | None = "@@ -1 +1 @@\n-old\n+new\n",
    previous: str | None = None,
) -> dict:
    return {
        "filename": filename,
        "status": status,
        "additions": 1,
        "deletions": 1,
        "changes": 2,
        "previous_filename": previous,
        "patch": patch,
        "blob_url": f"https://github.com/{ORG}/{REPO}/blob/sha/{filename}",
        "raw_url": f"https://github.com/{ORG}/{REPO}/raw/sha/{filename}",
        "contents_url": f"https://api.github.com/repos/{ORG}/{REPO}/contents/{filename}",
    }


def _review(
    review_id: int = 99,
    *,
    with_user: bool = True,
    state: str = "APPROVED",
    body: str | None = "Looks good.",
) -> dict:
    payload: dict = {
        "id": review_id,
        "user": None,
        "state": state,
        "body": body,
        "submitted_at": "2024-06-02T15:00:00Z",
        "commit_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "html_url": f"https://github.com/{ORG}/{REPO}/pull/7#pullrequestreview-{review_id}",
    }
    if with_user:
        payload["user"] = {
            "login": "reviewer",
            "avatar_url": "https://avatars.githubusercontent.com/u/2",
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


def test_map_pull_request_nullable_fields() -> None:
    summary = map_pull_request_summary(_pull(with_user=False, body=None))
    assert summary.user_login is None
    assert summary.user_avatar_url is None
    assert summary.body is None
    assert summary.head_ref == "feature/pr"
    assert summary.base_ref == "main"
    assert summary.head_sha.startswith("aaaa")
    assert summary.base_sha.startswith("bbbb")

    detail = map_pull_request_detail(_pull_detail())
    assert detail.merged is False
    assert detail.changed_files == 2


def test_map_changed_file_missing_patch() -> None:
    mapped = map_changed_file(_file(patch=None, previous="old.py", status="renamed"))
    assert mapped.patch is None
    assert mapped.previous_filename == "old.py"
    assert mapped.status == "renamed"
    assert mapped.blob_url is not None


def test_map_review_nullable_user() -> None:
    mapped = map_review_summary(_review(with_user=False, body=None, state="PENDING"))
    assert mapped.user_login is None
    assert mapped.user_avatar_url is None
    assert mapped.body is None
    assert mapped.state == "PENDING"
    assert mapped.commit_id is not None


@pytest.mark.parametrize("state", ["open", "closed", "all"])
def test_list_pull_requests_by_state(client: TestClient, state: str) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(return_value=([_pull(state=state if state != "all" else "open")], False)),
    ) as mocked:
        response = client.get(
            f"/api/v1/repositories/{ORG}/{REPO}/pull-requests?state={state}&page=1&per_page=10"
        )

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["number"] == 7
    assert body["items"][0]["title"] == "Pull request 7"
    assert body["items"][0]["user_login"] == "octocat"
    assert PAT not in response.text
    mocked.assert_awaited_once_with(
        ORG,
        REPO,
        state=state,
        page=1,
        per_page=10,
        sort="updated",
        direction="desc",
    )


def test_list_pull_requests_pagination(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(return_value=([_pull(8)], True)),
    ) as mocked:
        response = client.get(
            f"/api/v1/repositories/{ORG}/{REPO}/pull-requests?page=2&per_page=5"
        )

    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 2
    assert body["per_page"] == 5
    assert body["has_next"] is True
    mocked.assert_awaited_once_with(
        ORG,
        REPO,
        state="open",
        page=2,
        per_page=5,
        sort="updated",
        direction="desc",
    )


def test_list_pull_requests_empty(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(return_value=([], False)),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests")
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_list_pull_requests_draft_flag(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(return_value=([_pull(draft=True)], False)),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests")
    assert response.status_code == 200
    assert response.json()["items"][0]["draft"] is True


def test_get_pull_request_detail(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "get_pull_request",
        new=AsyncMock(return_value=_pull_detail(12)),
    ) as mocked:
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/12")

    assert response.status_code == 200
    body = response.json()
    assert body["number"] == 12
    assert body["head_ref"] == "feature/pr"
    assert body["base_ref"] == "main"
    assert body["additions"] == 10
    assert body["merged"] is False
    assert PAT not in response.text
    mocked.assert_awaited_once_with(ORG, REPO, 12)


def test_get_pull_request_not_found(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "get_pull_request",
        new=AsyncMock(side_effect=NotFoundError("Pull request not found.")),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/999")
    assert response.status_code == 404


def test_get_pull_request_invalid_number(client: TestClient) -> None:
    response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/not-a-number")
    assert response.status_code == 422


def test_list_changed_files_and_missing_patch(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_request_files",
        new=AsyncMock(
            return_value=(
                [
                    _file(),
                    _file("assets/logo.png", status="added", patch=None),
                ],
                True,
            )
        ),
    ) as mocked:
        response = client.get(
            f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/files?page=1&per_page=2"
        )

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["has_next"] is True
    assert body["items"][0]["patch"] is not None
    assert body["items"][1]["patch"] is None
    assert body["items"][1]["filename"] == "assets/logo.png"
    assert PAT not in response.text
    mocked.assert_awaited_once_with(ORG, REPO, 7, page=1, per_page=2)


def test_list_changed_files_empty(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_request_files",
        new=AsyncMock(return_value=([], False)),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/files")
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_list_changed_files_pagination(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_request_files",
        new=AsyncMock(return_value=([_file("page2.py")], False)),
    ) as mocked:
        response = client.get(
            f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/files?page=2&per_page=30"
        )
    assert response.status_code == 200
    mocked.assert_awaited_once_with(ORG, REPO, 7, page=2, per_page=30)


def test_list_reviews_success_and_nullable_reviewer(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_request_reviews",
        new=AsyncMock(
            return_value=(
                [_review(), _review(100, with_user=False, state="COMMENTED", body=None)],
                False,
            )
        ),
    ) as mocked:
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/reviews")

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["items"][0]["user_login"] == "reviewer"
    assert body["items"][0]["state"] == "APPROVED"
    assert body["items"][1]["user_login"] is None
    assert body["items"][1]["body"] is None
    assert PAT not in response.text
    mocked.assert_awaited_once_with(ORG, REPO, 7, page=1, per_page=30)


def test_list_reviews_empty(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_request_reviews",
        new=AsyncMock(return_value=([], False)),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/reviews")
    assert response.status_code == 200
    assert response.json()["items"] == []


def test_invalid_repository_for_pull_requests(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(side_effect=NotFoundError("Repository not found.")),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/missing/pull-requests")
    assert response.status_code == 404


def test_list_pull_requests_disconnected(tmp_path: Path) -> None:
    cfg = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "missing.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )
    app.dependency_overrides[settings_dependency] = lambda: cfg
    app.dependency_overrides[github_client] = (
        lambda: GitHubIntegrationService(cfg).build_client()
    )
    response = TestClient(app).get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests")
    app.dependency_overrides.clear()
    assert response.status_code == 400
    assert response.json()["code"] == "github_not_connected"


def test_permission_rate_limit_and_auth_errors(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(side_effect=GitHubPermissionError()),
    ):
        assert (
            client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests").status_code
            == 403
        )

    with patch.object(
        GitHubClient,
        "get_pull_request",
        new=AsyncMock(side_effect=GitHubRateLimitError()),
    ):
        assert (
            client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7").status_code
            == 429
        )

    with patch.object(
        GitHubClient,
        "list_pull_request_files",
        new=AsyncMock(side_effect=GitHubAuthError()),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/files")
    assert response.status_code == 401
    assert PAT not in response.text


def test_no_pull_request_persistence(client: TestClient, settings: Settings) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(return_value=([_pull()], False)),
    ):
        client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests")

    with patch.object(
        GitHubClient,
        "list_pull_request_files",
        new=AsyncMock(return_value=([_file()], False)),
    ):
        client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/files")

    with patch.object(
        GitHubClient,
        "list_pull_request_reviews",
        new=AsyncMock(return_value=([_review()], False)),
    ):
        client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/7/reviews")

    files = list(settings.credentials_path.parent.glob("*"))
    assert files == [settings.credentials_path]
    raw = settings.credentials_path.read_bytes()
    assert b"Pull request 7" not in raw
    assert b"api/app/main.py" not in raw
    assert PAT.encode() not in raw
