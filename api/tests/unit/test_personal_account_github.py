"""Personal-account GitHub owner support and hybrid credential resolution."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.clients.github_client import (
    OWNER_TYPE_USER,
    GitHubClient,
    OrganisationAccessResult,
    OrganisationDiscoveryResult,
    RepositoryAccessResult,
)
from app.change_intelligence.providers.hybrid_runtime import (
    HybridConfigurationError,
    require_hybrid_github_client,
)
from app.core.config import Settings
from app.core.exceptions import GitHubAuthError, GitHubPermissionError, NotFoundError
from app.schemas.github import OrganisationOption
from app.services.credential_store import (
    CONNECTION_STATUS_CONNECTED,
    CredentialStore,
    StoredGitHubConnection,
)
from app.services.github_integration_service import GitHubIntegrationService

PAT = "github_pat_personal_unit_test_token"
ORG_PAT = "github_pat_org_unit_test_token"


def _personal_result() -> OrganisationAccessResult:
    return OrganisationAccessResult(
        user={"login": "Nishty-00"},
        organisation={"login": "Nishty-00", "name": "Nishty-00", "type": "User"},
        membership=None,
        membership_verified=False,
        access_notes="Personal GitHub account verified for Nishty-00.",
        eligible_organisations=(),
        owner_type=OWNER_TYPE_USER,
    )


def _org_result() -> OrganisationAccessResult:
    return OrganisationAccessResult(
        user={"login": "octocat"},
        organisation={"login": "MindsNxt-Development", "name": "MindsNxt"},
        membership={"state": "active", "role": "member"},
        membership_verified=True,
        access_notes="Organisation membership verified for MindsNxt-Development.",
        eligible_organisations=(
            OrganisationOption(
                login="MindsNxt-Development",
                name="MindsNxt",
                role="member",
                owner_type="organisation",
            ),
        ),
        owner_type="organisation",
    )


@pytest.fixture
def mock_validate():
    with patch.object(
        GitHubClient,
        "validate_organisation_access",
        new_callable=AsyncMock,
    ) as mocked:
        yield mocked


def test_personal_and_organisation_connections_coexist(
    client: TestClient,
    settings: Settings,
    mock_validate: AsyncMock,
) -> None:
    mock_validate.return_value = _org_result()
    org_connect = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": ORG_PAT},
    )
    assert org_connect.status_code == 200
    assert org_connect.json()["organisation"] == "MindsNxt-Development"

    mock_validate.return_value = _personal_result()
    personal_connect = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert personal_connect.status_code == 200
    body = personal_connect.json()
    assert body["connected"] is True
    assert len(body["connections"]) == 2
    owners = {item["organisation"] for item in body["connections"]}
    assert owners == {"MindsNxt-Development", "Nishty-00"}
    owner_types = {
        item["organisation"]: item.get("owner_type") for item in body["connections"]
    }
    assert owner_types["Nishty-00"] == "user"
    assert owner_types["MindsNxt-Development"] == "organisation"
    assert PAT not in personal_connect.text
    assert ORG_PAT not in personal_connect.text


def test_invalid_pat_rejected(client: TestClient, mock_validate: AsyncMock) -> None:
    mock_validate.side_effect = GitHubAuthError("GitHub token is invalid, expired, or revoked.")
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "github_auth_error"
    assert PAT not in response.text


@pytest.mark.asyncio
async def test_validate_organisation_access_personal_when_no_orgs(
    settings: Settings,
) -> None:
    client = GitHubClient(settings, token=PAT, organisation=None)
    discovery = OrganisationDiscoveryResult(
        user={"login": "Nishty-00", "name": "Srushti"},
        eligible_organisations=(),
        memberships_by_login={},
    )
    with patch.object(
        client,
        "discover_eligible_organisations",
        new=AsyncMock(return_value=discovery),
    ):
        result = await client.validate_organisation_access()
    assert result.owner_type == OWNER_TYPE_USER
    assert result.access_verified is True
    assert result.membership_verified is False
    assert result.organisation["login"] == "Nishty-00"
    await client.aclose()


@pytest.mark.asyncio
async def test_single_org_plus_personal_requires_selection(settings: Settings) -> None:
    """A single org membership must not hide the personal-account owner option."""
    client = GitHubClient(settings, token=PAT, organisation=None)
    discovery = OrganisationDiscoveryResult(
        user={"login": "Nishty-00", "name": "Srushti"},
        eligible_organisations=(
            OrganisationOption(
                login="MindsNxt-Development",
                name="MindsNxt",
                role="member",
                owner_type="organisation",
            ),
        ),
        memberships_by_login={
            "mindsnxt-development": {"state": "active", "role": "member"},
        },
    )
    with patch.object(
        client,
        "discover_eligible_organisations",
        new=AsyncMock(return_value=discovery),
    ):
        result = await client.validate_organisation_access()
    assert result.access_verified is False
    logins = {item.login for item in result.eligible_organisations}
    assert logins == {"MindsNxt-Development", "Nishty-00"}
    owner_types = {
        item.login: item.owner_type for item in result.eligible_organisations
    }
    assert owner_types["Nishty-00"] == OWNER_TYPE_USER
    assert owner_types["MindsNxt-Development"] == "organisation"
    await client.aclose()


@pytest.mark.asyncio
async def test_explicit_personal_selection_with_org_memberships(
    settings: Settings,
) -> None:
    client = GitHubClient(settings, token=PAT, organisation="Nishty-00")
    discovery = OrganisationDiscoveryResult(
        user={"login": "Nishty-00", "name": "Srushti"},
        eligible_organisations=(
            OrganisationOption(
                login="MindsNxt-Development",
                name="MindsNxt",
                role="member",
                owner_type="organisation",
            ),
        ),
        memberships_by_login={
            "mindsnxt-development": {"state": "active", "role": "member"},
        },
    )
    with patch.object(
        client,
        "discover_eligible_organisations",
        new=AsyncMock(return_value=discovery),
    ):
        result = await client.validate_organisation_access("Nishty-00")
    assert result.owner_type == OWNER_TYPE_USER
    assert result.access_verified is True
    assert result.organisation["login"] == "Nishty-00"
    await client.aclose()


@pytest.mark.asyncio
async def test_validate_repository_access_reports_missing_checks(
    settings: Settings,
) -> None:
    client = GitHubClient(settings, token=PAT, organisation="Nishty-00")

    async def fake_request(method, path, **kwargs):
        response = MagicMock()
        if path == "/user":
            response.json.return_value = {"login": "Nishty-00"}
            return response
        if path == "/repos/Nishty-00/nexora-change-intelligence-demo":
            response.json.return_value = {
                "full_name": "Nishty-00/nexora-change-intelligence-demo",
                "private": True,
                "default_branch": "main",
            }
            return response
        if path.endswith("/contents/") or "/contents/" in path:
            response.json.return_value = []
            return response
        if path.endswith("/pulls"):
            response.json.return_value = []
            return response
        if "check-runs" in path:
            raise GitHubPermissionError("Checks: Read denied")
        raise AssertionError(f"unexpected path {path}")

    with (
        patch.object(client, "get_authenticated_user", new=AsyncMock(return_value={"login": "Nishty-00"})),
        patch.object(
            client,
            "get_repository",
            new=AsyncMock(
                return_value={
                    "full_name": "Nishty-00/nexora-change-intelligence-demo",
                    "private": True,
                    "default_branch": "main",
                }
            ),
        ),
        patch.object(client, "request", new=AsyncMock(side_effect=fake_request)),
    ):
        result = await client.validate_repository_access(
            "Nishty-00", "nexora-change-intelligence-demo"
        )
    assert result.can_read_metadata is True
    assert result.can_read_checks is False
    assert any("must not be treated as passing" in item.lower() for item in result.limitations)
    await client.aclose()


@pytest.mark.asyncio
async def test_validate_repository_access_missing_repo(settings: Settings) -> None:
    client = GitHubClient(settings, token=PAT, organisation="Nishty-00")
    with (
        patch.object(client, "get_authenticated_user", new=AsyncMock(return_value={"login": "Nishty-00"})),
        patch.object(
            client,
            "get_repository",
            new=AsyncMock(side_effect=NotFoundError("missing")),
        ),
    ):
        with pytest.raises(NotFoundError):
            await client.validate_repository_access("Nishty-00", "missing-repo")
    await client.aclose()


def test_hybrid_resolves_personal_account_connection(settings: Settings) -> None:
    store = CredentialStore(settings)
    store.add_connection(
        StoredGitHubConnection(
            organisation="MindsNxt-Development",
            personal_access_token=ORG_PAT,
            account_login="octocat",
            organisation_name="MindsNxt",
            membership_verified=True,
            status=CONNECTION_STATUS_CONNECTED,
            owner_type="organisation",
        )
    )
    store.add_connection(
        StoredGitHubConnection(
            organisation="Nishty-00",
            personal_access_token=PAT,
            account_login="Nishty-00",
            organisation_name="Nishty-00",
            membership_verified=False,
            status=CONNECTION_STATUS_CONNECTED,
            owner_type="user",
        )
    )
    hybrid = settings.model_copy(
        update={
            "ci_data_mode": "hybrid",
            "ci_hybrid_repository": "Nishty-00/nexora-change-intelligence-demo",
            "ci_hybrid_pr_task_map": (
                '{"Nishty-00/nexora-change-intelligence-demo#1":'
                '"team2:task:consume-reserved-inventory-after-payment"}'
            ),
        }
    )
    service = GitHubIntegrationService(hybrid, store)
    client = require_hybrid_github_client(hybrid, integration=service)
    assert client.organisation.casefold() == "nishty-00"
    assert "gh auth" not in (client.organisation or "").lower()


def test_hybrid_resolves_organisation_connection(settings: Settings) -> None:
    store = CredentialStore(settings)
    store.add_connection(
        StoredGitHubConnection(
            organisation="MindsNxt-Development",
            personal_access_token=ORG_PAT,
            account_login="octocat",
            membership_verified=True,
            status=CONNECTION_STATUS_CONNECTED,
            owner_type="organisation",
        )
    )
    hybrid = settings.model_copy(
        update={
            "ci_data_mode": "hybrid",
            "ci_hybrid_repository": "MindsNxt-Development/some-repo",
            "ci_hybrid_pr_task_map": "{}",
        }
    )
    service = GitHubIntegrationService(hybrid, store)
    client = require_hybrid_github_client(hybrid, integration=service)
    assert client.organisation == "MindsNxt-Development"


def test_hybrid_fail_closed_without_matching_owner(settings: Settings) -> None:
    store = CredentialStore(settings)
    store.add_connection(
        StoredGitHubConnection(
            organisation="MindsNxt-Development",
            personal_access_token=ORG_PAT,
            account_login="octocat",
            membership_verified=True,
            status=CONNECTION_STATUS_CONNECTED,
            owner_type="organisation",
        )
    )
    hybrid = settings.model_copy(
        update={
            "ci_data_mode": "hybrid",
            "ci_hybrid_repository": "Nishty-00/nexora-change-intelligence-demo",
            "ci_hybrid_pr_task_map": "{}",
        }
    )
    service = GitHubIntegrationService(hybrid, store)
    with pytest.raises(HybridConfigurationError) as exc:
        require_hybrid_github_client(hybrid, integration=service)
    assert "repository owner" in exc.value.message.lower()
    assert "nishty-00" in exc.value.message.casefold()
