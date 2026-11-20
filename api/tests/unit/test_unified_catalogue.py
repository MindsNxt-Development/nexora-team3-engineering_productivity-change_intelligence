"""Unified repository catalogue discovery and dedupe tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient, OrganisationDiscoveryResult
from app.core.config import Settings
from app.core.exceptions import GitHubAuthError, GitHubRateLimitError
from app.schemas.github import OrganisationOption
from app.schemas.repository import OrganisationRepositoryDiscovery, RepositorySummary
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService
from app.services.repository_service import RepositoryService
from app.services.unified_catalogue_service import UnifiedCatalogueService

PAT_1 = "github_pat_catalogue_one_do_not_leak"
PAT_2 = "github_pat_catalogue_two_do_not_leak"
ORG_A = "acme-org"
ORG_B = "beta-org"


def _repo(
    *,
    repo_id: int,
    owner: str,
    name: str,
    private: bool = False,
) -> RepositorySummary:
    return RepositorySummary(
        id=repo_id,
        name=name,
        full_name=f"{owner}/{name}",
        owner_login=owner,
        private=private,
        visibility="private" if private else "public",
        default_branch="main",
    )


def _discovery(
    organisation: str,
    repositories: list[RepositorySummary],
    *,
    pages_fetched: int = 1,
) -> OrganisationRepositoryDiscovery:
    return OrganisationRepositoryDiscovery(
        organisation=organisation,
        repositories=repositories,
        total_discovered=len(repositories),
        eligible_count=len(repositories),
        discovery_complete=True,
        pages_fetched=pages_fetched,
        truncated=False,
    )


def _seed_two_connections(settings: Settings) -> tuple[str, str]:
    store = CredentialStore(settings)
    first = store.add_connection(
        StoredGitHubConnection(
            organisation=ORG_A,
            personal_access_token=PAT_1,
            account_login="octocat",
            membership_verified=True,
        )
    )
    second = store.add_connection(
        StoredGitHubConnection(
            organisation=ORG_B,
            personal_access_token=PAT_2,
            account_login="hubot",
            membership_verified=True,
        )
    )
    return first.connection_id, second.connection_id


@pytest.mark.asyncio
async def test_repository_discovery_across_multiple_pats(settings: Settings) -> None:
    id_a, id_b = _seed_two_connections(settings)
    integration = GitHubIntegrationService(settings, CredentialStore(settings))
    service = UnifiedCatalogueService(settings, integration)

    async def fake_discover(self: RepositoryService):
        org = self._github.organisation
        if org == ORG_A:
            return _discovery(ORG_A, [_repo(repo_id=1, owner=ORG_A, name="alpha")])
        return _discovery(ORG_B, [_repo(repo_id=2, owner=ORG_B, name="beta")])

    with (
        patch.object(
            GitHubClient,
            "discover_eligible_organisations",
            new=AsyncMock(
                side_effect=[
                    OrganisationDiscoveryResult(
                        user={"login": "octocat"},
                        eligible_organisations=(
                            OrganisationOption(login=ORG_A, name=ORG_A, role="member"),
                        ),
                        memberships_by_login={},
                    ),
                    OrganisationDiscoveryResult(
                        user={"login": "hubot"},
                        eligible_organisations=(
                            OrganisationOption(login=ORG_B, name=ORG_B, role="member"),
                        ),
                        memberships_by_login={},
                    ),
                ]
            ),
        ),
        patch.object(
            RepositoryService,
            "discover_organisation_repositories",
            new=fake_discover,
        ),
    ):
        catalogue = await service.get_catalogue()

    assert catalogue.total_repositories == 2
    names = {item.full_name for item in catalogue.repositories}
    assert names == {f"{ORG_A}/alpha", f"{ORG_B}/beta"}
    by_name = {item.full_name: item for item in catalogue.repositories}
    assert by_name[f"{ORG_A}/alpha"].accessible_via == [id_a]
    assert by_name[f"{ORG_B}/beta"].accessible_via == [id_b]
    assert len(catalogue.connection_results) == 2


@pytest.mark.asyncio
async def test_multiple_organisations_accessible_through_one_pat(
    settings: Settings,
) -> None:
    store = CredentialStore(settings)
    connection = store.add_connection(
        StoredGitHubConnection(
            organisation=ORG_A,
            personal_access_token=PAT_1,
            account_login="octocat",
            membership_verified=True,
        )
    )
    integration = GitHubIntegrationService(settings, store)
    service = UnifiedCatalogueService(settings, integration)

    async def fake_discover(self: RepositoryService):
        org = self._github.organisation
        if org == ORG_A:
            return _discovery(ORG_A, [_repo(repo_id=1, owner=ORG_A, name="alpha")])
        return _discovery(ORG_B, [_repo(repo_id=2, owner=ORG_B, name="beta")])

    with (
        patch.object(
            GitHubClient,
            "discover_eligible_organisations",
            new=AsyncMock(
                return_value=OrganisationDiscoveryResult(
                    user={"login": "octocat"},
                    eligible_organisations=(
                        OrganisationOption(login=ORG_A, name=ORG_A, role="member"),
                        OrganisationOption(login=ORG_B, name=ORG_B, role="admin"),
                    ),
                    memberships_by_login={},
                )
            ),
        ),
        patch.object(
            RepositoryService,
            "discover_organisation_repositories",
            new=fake_discover,
        ),
    ):
        catalogue = await service.get_catalogue()

    assert catalogue.total_repositories == 2
    result = catalogue.connection_results[0]
    assert result.connection_id == connection.connection_id
    assert set(result.organisations_discovered) == {ORG_A, ORG_B}


@pytest.mark.asyncio
async def test_duplicate_repositories_across_pats_deduped(settings: Settings) -> None:
    id_a, id_b = _seed_two_connections(settings)
    integration = GitHubIntegrationService(settings, CredentialStore(settings))
    service = UnifiedCatalogueService(settings, integration)

    shared = _repo(repo_id=99, owner=ORG_A, name="shared", private=True)

    async def fake_discover(self: RepositoryService):
        return _discovery(self._github.organisation or ORG_A, [shared])

    with (
        patch.object(
            GitHubClient,
            "discover_eligible_organisations",
            new=AsyncMock(
                side_effect=[
                    OrganisationDiscoveryResult(
                        user={"login": "octocat"},
                        eligible_organisations=(
                            OrganisationOption(login=ORG_A, name=ORG_A, role="member"),
                        ),
                        memberships_by_login={},
                    ),
                    OrganisationDiscoveryResult(
                        user={"login": "hubot"},
                        eligible_organisations=(
                            OrganisationOption(login=ORG_A, name=ORG_A, role="member"),
                        ),
                        memberships_by_login={},
                    ),
                ]
            ),
        ),
        patch.object(
            RepositoryService,
            "discover_organisation_repositories",
            new=fake_discover,
        ),
    ):
        catalogue = await service.get_catalogue()

    assert catalogue.total_repositories == 1
    entry = catalogue.repositories[0]
    assert entry.full_name == f"{ORG_A}/shared"
    assert set(entry.accessible_via) == {id_a, id_b}
    assert entry.private is True


@pytest.mark.asyncio
async def test_one_pat_failing_does_not_block_others(settings: Settings) -> None:
    id_a, id_b = _seed_two_connections(settings)
    integration = GitHubIntegrationService(settings, CredentialStore(settings))
    service = UnifiedCatalogueService(settings, integration)

    call_state = {"n": 0}

    async def fake_eligible(self: GitHubClient, *args: Any, **kwargs: Any):
        call_state["n"] += 1
        if self._token == PAT_1:
            raise GitHubAuthError("revoked")
        return OrganisationDiscoveryResult(
            user={"login": "hubot"},
            eligible_organisations=(
                OrganisationOption(login=ORG_B, name=ORG_B, role="member"),
            ),
            memberships_by_login={},
        )

    async def fake_discover(self: RepositoryService):
        return _discovery(ORG_B, [_repo(repo_id=2, owner=ORG_B, name="beta")])

    with (
        patch.object(
            GitHubClient,
            "discover_eligible_organisations",
            new=fake_eligible,
        ),
        patch.object(
            RepositoryService,
            "discover_organisation_repositories",
            new=fake_discover,
        ),
    ):
        catalogue = await service.get_catalogue()

    assert catalogue.total_repositories == 1
    assert catalogue.repositories[0].full_name == f"{ORG_B}/beta"
    assert catalogue.repositories[0].accessible_via == [id_b]
    by_id = {item.connection_id: item for item in catalogue.connection_results}
    assert by_id[id_a].status == "invalid"
    assert by_id[id_b].status == "connected"


@pytest.mark.asyncio
async def test_catalogue_handles_rate_limit_per_connection(settings: Settings) -> None:
    id_a, id_b = _seed_two_connections(settings)
    integration = GitHubIntegrationService(settings, CredentialStore(settings))
    service = UnifiedCatalogueService(settings, integration)

    async def fake_eligible(self: GitHubClient, *args: Any, **kwargs: Any):
        org = ORG_A if self._token == PAT_1 else ORG_B
        return OrganisationDiscoveryResult(
            user={"login": "octocat"},
            eligible_organisations=(
                OrganisationOption(login=org, name=org, role="member"),
            ),
            memberships_by_login={},
        )

    async def fake_discover(self: RepositoryService):
        org = self._github.organisation
        if org == ORG_A:
            raise GitHubRateLimitError("GitHub API rate limit exceeded.")
        return _discovery(
            ORG_B,
            [_repo(repo_id=2, owner=ORG_B, name="beta")],
            pages_fetched=2,
        )

    with (
        patch.object(
            GitHubClient,
            "discover_eligible_organisations",
            new=fake_eligible,
        ),
        patch.object(
            RepositoryService,
            "discover_organisation_repositories",
            new=fake_discover,
        ),
    ):
        catalogue = await service.get_catalogue()

    assert catalogue.total_repositories == 1
    assert catalogue.repositories[0].accessible_via == [id_b]
    by_id = {item.connection_id: item for item in catalogue.connection_results}
    assert by_id[id_a].truncated is True or by_id[id_a].discovery_complete is False
    assert by_id[id_b].repositories_discovered == 1
    assert any("rate limit" in w.lower() for w in catalogue.warnings)


def test_catalogue_api_endpoint(client: TestClient, settings: Settings) -> None:
    _seed_two_connections(settings)

    async def fake_eligible(self: GitHubClient, *args: Any, **kwargs: Any):
        org = ORG_A if self._token == PAT_1 else ORG_B
        return OrganisationDiscoveryResult(
            user={"login": "octocat"},
            eligible_organisations=(
                OrganisationOption(login=org, name=org, role="member"),
            ),
            memberships_by_login={},
        )

    async def fake_discover(self: RepositoryService):
        org = self._github.organisation or ORG_A
        return _discovery(
            org, [_repo(repo_id=abs(hash(org)) % 1000 + 1, owner=org, name="svc")]
        )

    with (
        patch.object(GitHubClient, "discover_eligible_organisations", new=fake_eligible),
        patch.object(
            RepositoryService,
            "discover_organisation_repositories",
            new=fake_discover,
        ),
    ):
        response = client.get("/api/v1/repositories/catalogue")
        refresh = client.post("/api/v1/repositories/catalogue/refresh")

    assert response.status_code == 200
    body = response.json()
    assert body["total_repositories"] == 2
    assert PAT_1 not in response.text
    assert PAT_2 not in response.text
    assert refresh.status_code == 200
    assert refresh.json()["total_repositories"] == 2
