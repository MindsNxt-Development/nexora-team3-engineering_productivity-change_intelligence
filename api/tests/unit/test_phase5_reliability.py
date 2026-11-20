"""Phase 5 — direct retrieval reliability, pagination and error handling."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import (
    GitHubAPIError,
    GitHubAuthError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)
from app.core.security import redact_secrets
from app.dependencies import github_client, settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_phase5_reliability_secret_token"
ORG = "acme-org"
REPO = "alpha"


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
        github_api_retry_backoff_seconds=0.0,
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


def _gh_client(settings: Settings, *, retries: int = 0) -> GitHubClient:
    return GitHubClient(
        Settings(
            credentials_encryption_key=settings.credentials_encryption_key,
            credentials_file_path=str(settings.credentials_path),
            workflow_registry_file_path=settings.workflow_registry_file_path,
            github_api_timeout_seconds=1.0,
            github_api_transient_retries=retries,
            github_api_retry_backoff_seconds=0.0,
            github_api_base_url=settings.github_api_base_url,
        ),
        token=PAT,
        organisation=ORG,
    )


def _response(
    status: int,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    text: str = "",
    path: str = "/user",
) -> httpx.Response:
    request = httpx.Request("GET", f"https://api.github.com{path}")
    if json_body is not None:
        return httpx.Response(status, headers=headers or {}, json=json_body, request=request)
    return httpx.Response(status, headers=headers or {}, text=text, request=request)


# --- Centralized GitHub error mapping ---------------------------------------


def test_raise_for_status_401(settings: Settings) -> None:
    client = _gh_client(settings)
    with pytest.raises(GitHubAuthError):
        client._raise_for_status(_response(401), path="/user")


def test_raise_for_status_403_permission(settings: Settings) -> None:
    client = _gh_client(settings)
    with pytest.raises(GitHubPermissionError):
        client._raise_for_status(
            _response(403, text="Resource not accessible by personal access token"),
            path="/repos/acme/alpha",
        )


def test_raise_for_status_403_rate_limit_header(settings: Settings) -> None:
    client = _gh_client(settings)
    with pytest.raises(GitHubRateLimitError) as exc_info:
        client._raise_for_status(
            _response(
                403,
                headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"},
                text="API rate limit exceeded",
            ),
            path="/user",
        )
    assert exc_info.value.reset_at == 1700000000


def test_raise_for_status_429_with_retry_after(settings: Settings) -> None:
    client = _gh_client(settings)
    with pytest.raises(GitHubRateLimitError) as exc_info:
        client._raise_for_status(
            _response(429, headers={"Retry-After": "60"}, text="rate limit"),
            path="/user",
        )
    assert exc_info.value.retry_after == 60


def test_raise_for_status_404_resource_paths(settings: Settings) -> None:
    client = _gh_client(settings)
    with pytest.raises(NotFoundError, match="Pull request not found"):
        client._raise_for_status(_response(404), path="/repos/a/b/pulls/9")
    with pytest.raises(NotFoundError, match="Repository not found"):
        client._raise_for_status(_response(404), path="/repos/a/b")
    with pytest.raises(NotFoundError, match="Branch or commit"):
        client._raise_for_status(_response(404), path="/repos/a/b/commits")


def test_raise_for_status_422_validation(settings: Settings) -> None:
    client = _gh_client(settings)
    with pytest.raises(GitHubValidationError):
        client._raise_for_status(_response(422, text="Validation Failed"), path="/repos/a/b/commits")


def test_raise_for_status_5xx(settings: Settings) -> None:
    client = _gh_client(settings)
    with pytest.raises(GitHubAPIError) as exc_info:
        client._raise_for_status(_response(503, text="unavailable"), path="/user")
    assert exc_info.value.status_code == 503


# --- Request transport errors and retries -----------------------------------


@pytest.mark.asyncio
async def test_request_timeout(settings: Settings) -> None:
    client = _gh_client(settings, retries=0)

    class _TimeoutClient:
        async def __aenter__(self) -> "_TimeoutClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            raise httpx.TimeoutException("timed out")

    with patch("app.clients.github_client.httpx.AsyncClient", return_value=_TimeoutClient()):
        with pytest.raises(GitHubTimeoutError):
            await client.get_authenticated_user()


@pytest.mark.asyncio
async def test_request_connection_failure(settings: Settings) -> None:
    client = _gh_client(settings, retries=0)

    class _ConnectClient:
        async def __aenter__(self) -> "_ConnectClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

    with patch("app.clients.github_client.httpx.AsyncClient", return_value=_ConnectClient()):
        with pytest.raises(GitHubUnavailableError):
            await client.get_authenticated_user()


@pytest.mark.asyncio
async def test_bounded_retry_on_transient_5xx_then_success(settings: Settings) -> None:
    client = _gh_client(settings, retries=2)
    calls = {"count": 0}

    class _FlakyClient:
        async def __aenter__(self) -> "_FlakyClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            calls["count"] += 1
            if calls["count"] < 3:
                return _response(502, text="bad gateway", path="/user")
            return _response(200, json_body={"login": "octocat"}, path="/user")

    with patch("app.clients.github_client.httpx.AsyncClient", return_value=_FlakyClient()):
        payload = await client.get_authenticated_user()

    assert payload["login"] == "octocat"
    assert calls["count"] == 3


@pytest.mark.asyncio
async def test_no_retry_on_auth_error(settings: Settings) -> None:
    client = _gh_client(settings, retries=2)
    calls = {"count": 0}

    class _AuthClient:
        async def __aenter__(self) -> "_AuthClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            calls["count"] += 1
            return _response(401, text="bad credentials", path="/user")

    with patch("app.clients.github_client.httpx.AsyncClient", return_value=_AuthClient()):
        with pytest.raises(GitHubAuthError):
            await client.get_authenticated_user()
    assert calls["count"] == 1


@pytest.mark.asyncio
async def test_retry_exhausted_on_5xx(settings: Settings) -> None:
    client = _gh_client(settings, retries=1)
    calls = {"count": 0}

    class _AlwaysBad:
        async def __aenter__(self) -> "_AlwaysBad":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            calls["count"] += 1
            return _response(503, text="unavailable", path="/user")

    with patch("app.clients.github_client.httpx.AsyncClient", return_value=_AlwaysBad()):
        with pytest.raises(GitHubAPIError):
            await client.get_authenticated_user()
    assert calls["count"] == 2


# --- HTTP API error responses -----------------------------------------------


def test_http_401_auth_error(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubAuthError()),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 401
    assert response.json()["code"] == "github_auth_error"
    assert PAT not in response.text


def test_http_403_permission_vs_429_rate_limit(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubPermissionError()),
    ):
        assert client.get("/api/v1/repositories").status_code == 403

    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(
            side_effect=GitHubRateLimitError(
                "GitHub API rate limit exceeded. Retry after approximately 30 seconds.",
                retry_after=30,
                reset_at=1700000000,
            )
        ),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 429
    assert response.headers.get("Retry-After") == "30"
    assert response.json()["code"] == "github_rate_limit"
    assert PAT not in response.text


def test_http_404_and_422(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "get_repository",
        new=AsyncMock(side_effect=NotFoundError("Repository not found.")),
    ):
        assert client.get(f"/api/v1/repositories/{ORG}/missing").status_code == 404

    with patch.object(
        GitHubClient,
        "list_repository_commits",
        new=AsyncMock(side_effect=GitHubValidationError()),
    ):
        response = client.get(f"/api/v1/repositories/{ORG}/{REPO}/commits?sha=bad")
    assert response.status_code == 422
    assert response.json()["code"] == "github_validation_error"


def test_http_timeout_and_unavailable(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubTimeoutError()),
    ):
        assert client.get("/api/v1/repositories").status_code == 504

    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubUnavailableError()),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 503
    assert response.json()["code"] == "github_unavailable"


def test_http_5xx_mapped_to_bad_gateway(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(side_effect=GitHubAPIError("server error", status_code=500)),
    ):
        response = client.get("/api/v1/repositories")
    assert response.status_code == 502
    assert response.json()["code"] == "github_api_error"


# --- Pagination across endpoints --------------------------------------------


@pytest.mark.parametrize(
    ("path", "method_name", "kwargs"),
    [
        ("/api/v1/repositories", "list_organisation_repositories", {}),
        (f"/api/v1/repositories/{ORG}/{REPO}/branches", "list_repository_branches", {}),
        (
            f"/api/v1/repositories/{ORG}/{REPO}/commits?sha=main",
            "list_repository_commits",
            {},
        ),
        (
            f"/api/v1/repositories/{ORG}/{REPO}/pull-requests",
            "list_pull_requests",
            {},
        ),
        (
            f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/1/files",
            "list_pull_request_files",
            {},
        ),
        (
            f"/api/v1/repositories/{ORG}/{REPO}/pull-requests/1/reviews",
            "list_pull_request_reviews",
            {},
        ),
    ],
)
def test_paginated_endpoints_first_page_and_has_next(
    client: TestClient,
    path: str,
    method_name: str,
    kwargs: dict[str, Any],
) -> None:
    with patch.object(
        GitHubClient,
        method_name,
        new=AsyncMock(return_value=([], True)),
    ) as mocked:
        response = client.get(f"{path}{'&' if '?' in path else '?'}page=1&per_page=10")
    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 1
    assert body["per_page"] == 10
    assert body["has_next"] is True
    assert body["items"] == []
    assert mocked.await_count == 1


def test_paginated_endpoints_subsequent_page(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_repository_branches",
        new=AsyncMock(return_value=([], False)),
    ) as mocked:
        response = client.get(
            f"/api/v1/repositories/{ORG}/{REPO}/branches?page=3&per_page=25"
        )
    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 3
    assert body["per_page"] == 25
    assert body["has_next"] is False
    mocked.assert_awaited_once_with(ORG, REPO, page=3, per_page=25)


def test_invalid_page_and_per_page_rejected(client: TestClient) -> None:
    assert client.get("/api/v1/repositories?page=0").status_code == 422
    assert client.get("/api/v1/repositories?per_page=0").status_code == 422
    assert client.get("/api/v1/repositories?per_page=101").status_code == 422
    assert (
        client.get(f"/api/v1/repositories/{ORG}/{REPO}/branches?page=-1").status_code
        == 422
    )


def test_max_page_size_accepted(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_organisation_repositories",
        new=AsyncMock(return_value=([], False)),
    ) as mocked:
        response = client.get("/api/v1/repositories?page=1&per_page=100")
    assert response.status_code == 200
    assert response.json()["per_page"] == 100
    assert mocked.await_args.kwargs["per_page"] == 100


# --- Security ----------------------------------------------------------------


def test_pat_never_in_error_or_success_payloads(client: TestClient) -> None:
    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(
            return_value=(
                [
                    {
                        "number": 1,
                        "title": "PR",
                        "body": None,
                        "state": "open",
                        "draft": False,
                        "user": {"login": "octocat", "avatar_url": "https://x"},
                        "created_at": "2024-01-01T00:00:00Z",
                        "updated_at": "2024-01-01T00:00:00Z",
                        "closed_at": None,
                        "merged_at": None,
                        "html_url": "https://github.com/acme-org/alpha/pull/1",
                        "base": {"ref": "main", "sha": "b" * 40},
                        "head": {"ref": "f", "sha": "a" * 40},
                    }
                ],
                False,
            )
        ),
    ):
        ok = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests")
    assert ok.status_code == 200
    assert PAT not in ok.text

    with patch.object(
        GitHubClient,
        "list_pull_requests",
        new=AsyncMock(side_effect=GitHubAuthError()),
    ):
        err = client.get(f"/api/v1/repositories/{ORG}/{REPO}/pull-requests")
    assert err.status_code == 401
    assert PAT not in err.text
    assert "github_pat" not in err.text


def test_redact_secrets_removes_pat() -> None:
    message = f"Authorization: Bearer {PAT} failed"
    assert PAT not in redact_secrets(message, PAT)


def test_disconnect_deletes_encrypted_file(client: TestClient, settings: Settings) -> None:
    assert settings.credentials_path.exists()
    response = client.delete("/api/v1/integrations/github/disconnect")
    assert response.status_code == 200
    assert not settings.credentials_path.exists()


def test_error_logging_does_not_include_pat(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    client = _gh_client(settings)
    with caplog.at_level("INFO"):
        with pytest.raises(GitHubAuthError):
            client._raise_for_status(
                _response(401, text=f"bad credentials token={PAT}"),
                path="/user",
            )
    assert PAT not in caplog.text


@pytest.mark.asyncio
async def test_membership_list_uses_standardized_params(settings: Settings) -> None:
    client = _gh_client(settings)
    response = _response(
        200,
        json_body=[],
        headers={},
        path="/user/memberships/orgs",
    )
    with patch.object(client, "request", new=AsyncMock(return_value=response)) as mocked:
        memberships = await client.list_active_organisation_memberships()
    assert memberships == []
    mocked.assert_awaited_once()
    params = mocked.await_args.kwargs["params"]
    assert params["page"] == 1
    assert params["per_page"] == 100
    assert params["state"] == "active"
