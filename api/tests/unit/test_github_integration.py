"""Phase 1 GitHub PAT-only connect / validate / status / disconnect tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient, OrganisationAccessResult
from app.core.config import Settings
from app.core.exceptions import (
    GitHubAuthError,
    GitHubNoEligibleOrganisationError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
)
from app.core.security import redact_secrets
from app.schemas.github import OrganisationOption
from app.services.credential_store import CredentialStore
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_unit_test_token_do_not_leak"
ORG = "acme-org"
ORG_B = "beta-org"


def _single_org_result() -> OrganisationAccessResult:
    return OrganisationAccessResult(
        user={"login": "octocat"},
        organisation={"login": ORG, "name": "Acme Organisation"},
        membership={"state": "active", "role": "member"},
        membership_verified=True,
        access_notes=f"Organisation membership verified for {ORG} (role=member).",
        eligible_organisations=(
            OrganisationOption(login=ORG, name="Acme Organisation", role="member"),
        ),
    )


def _multi_org_selection_result() -> OrganisationAccessResult:
    options = (
        OrganisationOption(login=ORG, name="Acme Organisation", role="member"),
        OrganisationOption(login=ORG_B, name="Beta Organisation", role="admin"),
    )
    return OrganisationAccessResult(
        user={"login": "octocat"},
        organisation={},
        membership=None,
        membership_verified=False,
        access_notes="Multiple eligible organisations detected (2). Select one organisation to complete the connection.",
        eligible_organisations=options,
    )


@pytest.fixture
def mock_validate():
    with patch.object(
        GitHubClient,
        "validate_organisation_access",
        new_callable=AsyncMock,
    ) as mocked:
        yield mocked


def test_status_disconnected(client: TestClient) -> None:
    response = client.get("/api/v1/integrations/github/status")
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is False
    assert body["connection_status"] == "disconnected"
    assert PAT not in response.text


def test_pat_only_auto_detect_and_persist(
    client: TestClient,
    settings: Settings,
    mock_validate: AsyncMock,
) -> None:
    mock_validate.return_value = _single_org_result()

    connect = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert connect.status_code == 200
    body = connect.json()
    assert body["connected"] is True
    assert body["connection_status"] == "connected"
    assert body["organisation"] == ORG
    assert body["organisation_name"] == "Acme Organisation"
    assert body["account_login"] == "octocat"
    assert body["membership_verified"] is True
    assert body["last_validated_at"]
    assert PAT not in connect.text
    assert "personal_access_token" not in body

    mock_validate.assert_awaited()
    assert mock_validate.await_args.args[0] is None

    restarted = GitHubIntegrationService(settings, CredentialStore(settings))
    status = restarted.get_status()
    assert status.connected is True
    assert status.organisation == ORG
    assert settings.credentials_path.exists()
    assert PAT.encode() not in settings.credentials_path.read_bytes()


def test_connect_invalid_pat(client: TestClient, mock_validate: AsyncMock) -> None:
    mock_validate.side_effect = GitHubAuthError()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "github_auth_error"
    assert PAT not in response.text


def test_connect_expired_pat(client: TestClient, mock_validate: AsyncMock) -> None:
    mock_validate.side_effect = GitHubAuthError(
        "GitHub token is invalid, expired, or revoked."
    )
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 401
    assert "expired" in response.json()["message"].lower() or response.json()["code"] == (
        "github_auth_error"
    )


def _personal_account_result() -> OrganisationAccessResult:
    return OrganisationAccessResult(
        user={"login": "Nishty-00", "name": "Srushti"},
        organisation={"login": "Nishty-00", "name": "Srushti", "type": "User"},
        membership=None,
        membership_verified=False,
        access_notes=(
            "Personal GitHub account verified for Nishty-00. "
            "Organisation membership is not required for personal-account repository owners."
        ),
        eligible_organisations=(),
        owner_type="user",
    )


def test_connect_personal_account_without_organisations(
    client: TestClient,
    mock_validate: AsyncMock,
    settings: Settings,
) -> None:
    mock_validate.return_value = _personal_account_result()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is True
    assert body["organisation"] == "Nishty-00"
    assert body["account_login"] == "Nishty-00"
    assert body["owner_type"] == "user"
    assert body["membership_verified"] is False
    assert PAT not in response.text
    assert settings.credentials_path.exists()
    store = CredentialStore(settings)
    stored = store.load()
    assert stored is not None
    assert stored.owner_type == "user"
    assert stored.organisation == "Nishty-00"
    assert PAT.encode() not in settings.credentials_path.read_bytes()


def test_connect_no_identity_still_rejected(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.side_effect = GitHubNoEligibleOrganisationError()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "github_no_eligible_organisation"
    assert not settings.credentials_path.exists()


def test_connect_multiple_organisations_requires_selection(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.return_value = _multi_org_selection_result()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is False
    assert body["connection_status"] == "selection_required"
    assert len(body["eligible_organisations"]) == 2
    logins = {item["login"] for item in body["eligible_organisations"]}
    assert logins == {ORG, ORG_B}
    assert PAT not in response.text
    assert not settings.credentials_path.exists()


def test_connect_after_organisation_selection(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.return_value = _single_org_result()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT, "organisation": ORG},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is True
    assert body["organisation"] == ORG
    assert settings.credentials_path.exists()
    mock_validate.assert_awaited()
    assert mock_validate.await_args.args[0] == ORG


def test_connect_insufficient_permissions(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.side_effect = GitHubPermissionError()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "github_permission_error"


def test_connect_rate_limit(client: TestClient, mock_validate: AsyncMock) -> None:
    mock_validate.side_effect = GitHubRateLimitError()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 429


def test_connect_timeout(client: TestClient, mock_validate: AsyncMock) -> None:
    mock_validate.side_effect = GitHubTimeoutError()
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 504


def test_validate_pat_only_auto_detect(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.return_value = _single_org_result()
    response = client.post(
        "/api/v1/integrations/github/validate",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["organisation"] == ORG
    assert body["selection_required"] is False
    assert PAT not in response.text


def test_validate_multiple_requires_selection(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.return_value = _multi_org_selection_result()
    response = client.post(
        "/api/v1/integrations/github/validate",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert body["selection_required"] is True
    assert len(body["eligible_organisations"]) == 2


def test_validate_stored_connection(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.return_value = _single_org_result()
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    response = client.post("/api/v1/integrations/github/validate", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["organisation"] == ORG
    assert body["account_login"] == "octocat"
    assert PAT not in response.text


def test_disconnect_clears_credentials(
    client: TestClient,
    settings: Settings,
    mock_validate: AsyncMock,
) -> None:
    mock_validate.return_value = _single_org_result()
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert settings.credentials_path.exists()

    response = client.delete("/api/v1/integrations/github/disconnect")
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is False
    assert body["connection_status"] == "disconnected"
    assert not settings.credentials_path.exists()

    status = client.get("/api/v1/integrations/github/status")
    assert status.json()["connected"] is False


def test_pat_redacted_from_logs() -> None:
    message = f"Authorization Bearer {PAT} failed for {ORG}"
    assert PAT not in redact_secrets(message, PAT)


@pytest.mark.asyncio
async def test_github_client_timeout_maps_error(settings: Settings) -> None:
    client = GitHubClient(settings, token=PAT, organisation=ORG)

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


def test_github_client_rate_limit_header(settings: Settings) -> None:
    client = GitHubClient(settings, token=PAT, organisation=ORG)
    response = httpx.Response(
        403,
        headers={"X-RateLimit-Remaining": "0"},
        request=httpx.Request("GET", "https://api.github.com/user"),
    )
    with pytest.raises(GitHubRateLimitError):
        client._raise_for_status(response, path="/user")


@pytest.mark.asyncio
async def test_discover_paginates_memberships(settings: Settings) -> None:
    client = GitHubClient(settings, token=PAT)
    page_one = httpx.Response(
        200,
        json=[
            {
                "state": "active",
                "role": "member",
                "organization": {"login": ORG, "id": 1},
            }
        ],
        headers={
            "Link": '<https://api.github.com/user/memberships/orgs?page=2>; rel="next"'
        },
        request=httpx.Request("GET", "https://api.github.com/user/memberships/orgs"),
    )
    page_two = httpx.Response(
        200,
        json=[
            {
                "state": "active",
                "role": "admin",
                "organization": {"login": ORG_B, "id": 2},
            }
        ],
        headers={},
        request=httpx.Request("GET", "https://api.github.com/user/memberships/orgs"),
    )

    with patch.object(
        client,
        "request",
        new=AsyncMock(side_effect=[page_one, page_two]),
    ):
        memberships = await client.list_active_organisation_memberships()

    assert len(memberships) == 2
    assert memberships[0]["organization"]["login"] == ORG
    assert memberships[1]["organization"]["login"] == ORG_B


def test_missing_encryption_key_on_connect(
    client: TestClient,
    credentials_file,
    mock_validate: AsyncMock,
) -> None:
    mock_validate.return_value = _single_org_result()
    broken = Settings(
        credentials_encryption_key="",
        credentials_file_path=str(credentials_file),
    )
    from app.dependencies import settings_dependency
    from app.main import app

    app.dependency_overrides[settings_dependency] = lambda: broken
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 500
    assert response.json()["code"] == "credential_encryption_error"
