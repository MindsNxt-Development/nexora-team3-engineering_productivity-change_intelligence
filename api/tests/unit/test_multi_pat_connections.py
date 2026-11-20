"""Multi-PAT credential management and connection API tests (Phase 1)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.clients.github_client import GitHubClient, OrganisationAccessResult
from app.core.config import Settings
from app.core.exceptions import GitHubAuthError, GitHubRateLimitError
from app.schemas.github import OrganisationOption
from app.services.credential_store import CredentialStore, StoredGitHubConnection
from app.services.github_integration_service import GitHubIntegrationService

PAT_1 = "github_pat_unit_test_token_one_do_not_leak"
PAT_2 = "github_pat_unit_test_token_two_do_not_leak"
PAT_3 = "github_pat_unit_test_token_three_do_not_leak"
ORG_A = "acme-org"
ORG_B = "beta-org"
ORG_C = "gamma-org"


def _result(
    org: str,
    *,
    name: str | None = None,
    login: str = "octocat",
    extra_orgs: tuple[OrganisationOption, ...] = (),
) -> OrganisationAccessResult:
    primary = OrganisationOption(login=org, name=name or org, role="member")
    eligible = (primary, *extra_orgs)
    return OrganisationAccessResult(
        user={"login": login},
        organisation={"login": org, "name": name or org},
        membership={"state": "active", "role": "member"},
        membership_verified=True,
        access_notes=f"Organisation membership verified for {org} (role=member).",
        eligible_organisations=eligible,
    )


@pytest.fixture
def mock_validate():
    with patch.object(
        GitHubClient,
        "validate_organisation_access",
        new_callable=AsyncMock,
    ) as mocked:
        yield mocked


def test_first_pat_connection(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.return_value = _result(ORG_A, name="Acme")
    response = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is True
    assert body["organisation"] == ORG_A
    assert len(body["connections"]) == 1
    assert body["connections"][0]["connection_id"]
    assert body["connection_id"] == body["connections"][0]["connection_id"]
    assert PAT_1 not in response.text
    assert "personal_access_token" not in body
    assert settings.credentials_path.exists()
    assert PAT_1.encode() not in settings.credentials_path.read_bytes()


def test_add_second_pat_after_first(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A, name="Acme"),
        _result(ORG_B, name="Beta", login="hubot"),
    ]
    first = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    assert first.status_code == 200
    first_id = first.json()["connections"][0]["connection_id"]

    second = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_2, "organisation": ORG_B},
    )
    assert second.status_code == 200
    body = second.json()
    assert body["connected"] is True
    assert len(body["connections"]) == 2
    ids = {item["connection_id"] for item in body["connections"]}
    assert first_id in ids
    assert len(ids) == 2
    orgs = {item["organisation"] for item in body["connections"]}
    assert orgs == {ORG_A, ORG_B}
    assert PAT_1 not in second.text
    assert PAT_2 not in second.text

    # Existing first connection remains intact on disk.
    store = CredentialStore(settings)
    connections = store.load_all()
    assert len(connections) == 2
    by_org = {item.organisation: item for item in connections}
    assert by_org[ORG_A].personal_access_token == PAT_1
    assert by_org[ORG_B].personal_access_token == PAT_2


def test_add_multiple_pats_incrementally(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A),
        _result(ORG_B, login="hubot"),
        _result(ORG_C, login="monalisa"),
    ]
    for pat in (PAT_1, PAT_2, PAT_3):
        response = client.post(
            "/api/v1/integrations/github/connect",
            json={"personal_access_token": pat},
        )
        assert response.status_code == 200

    listed = client.get("/api/v1/integrations/github/connections")
    assert listed.status_code == 200
    body = listed.json()
    assert body["connection_count"] == 3
    assert len(body["connections"]) == 3
    assert {item["organisation"] for item in body["connections"]} == {
        ORG_A,
        ORG_B,
        ORG_C,
    }
    assert PAT_1 not in listed.text
    assert PAT_2 not in listed.text
    assert PAT_3 not in listed.text


def test_independent_token_validation(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A),
        _result(ORG_B, login="hubot"),
        _result(ORG_A),  # re-validate first
        GitHubAuthError("GitHub token is invalid, expired, or revoked."),
    ]
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    second = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_2},
    )
    id_a = next(
        item["connection_id"]
        for item in second.json()["connections"]
        if item["organisation"] == ORG_A
    )
    id_b = next(
        item["connection_id"]
        for item in second.json()["connections"]
        if item["organisation"] == ORG_B
    )

    ok = client.post(f"/api/v1/integrations/github/connections/{id_a}/validate")
    assert ok.status_code == 200
    assert ok.json()["valid"] is True
    assert ok.json()["connection_id"] == id_a
    assert PAT_1 not in ok.text

    bad = client.post(f"/api/v1/integrations/github/connections/{id_b}/validate")
    assert bad.status_code == 200
    assert bad.json()["valid"] is False
    assert bad.json()["status"] == "invalid"
    assert bad.json()["connection_id"] == id_b

    status = client.get("/api/v1/integrations/github/status")
    body = status.json()
    assert body["connected"] is True
    by_id = {item["connection_id"]: item for item in body["connections"]}
    assert by_id[id_a]["status"] == "connected"
    assert by_id[id_b]["status"] == "invalid"


def test_independent_token_disconnection(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A),
        _result(ORG_B, login="hubot"),
    ]
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    second = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_2},
    )
    id_a = next(
        item["connection_id"]
        for item in second.json()["connections"]
        if item["organisation"] == ORG_A
    )
    id_b = next(
        item["connection_id"]
        for item in second.json()["connections"]
        if item["organisation"] == ORG_B
    )

    removed = client.delete(f"/api/v1/integrations/github/connections/{id_a}")
    assert removed.status_code == 200
    body = removed.json()
    assert body["connected"] is True
    assert len(body["connections"]) == 1
    assert body["connections"][0]["connection_id"] == id_b
    assert body["organisation"] == ORG_B

    store = CredentialStore(settings)
    remaining = store.load_all()
    assert len(remaining) == 1
    assert remaining[0].personal_access_token == PAT_2


def test_existing_connections_intact_when_another_pat_added(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A),
        _result(ORG_B, login="hubot"),
    ]
    first = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    first_id = first.json()["connections"][0]["connection_id"]
    first_validated = first.json()["last_validated_at"]

    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_2},
    )

    store = CredentialStore(settings)
    connections = store.load_all()
    assert len(connections) == 2
    original = next(item for item in connections if item.connection_id == first_id)
    assert original.personal_access_token == PAT_1
    assert original.organisation == ORG_A
    assert original.last_validated_at == first_validated


def test_disconnect_unknown_connection_returns_404(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.return_value = _result(ORG_A)
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    response = client.delete(
        "/api/v1/integrations/github/connections/does-not-exist"
    )
    assert response.status_code == 404


def test_legacy_disconnect_all_still_works(
    client: TestClient, mock_validate: AsyncMock, settings: Settings
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A),
        _result(ORG_B, login="hubot"),
    ]
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_2},
    )
    response = client.delete("/api/v1/integrations/github/disconnect")
    assert response.status_code == 200
    assert response.json()["connected"] is False
    assert response.json()["connections"] == []
    assert not settings.credentials_path.exists()


def test_tokens_never_exposed_in_connection_list(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A),
        _result(ORG_B, login="hubot"),
    ]
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_2},
    )
    for path in (
        "/api/v1/integrations/github/status",
        "/api/v1/integrations/github/connections",
    ):
        response = client.get(path)
        text = response.text
        assert PAT_1 not in text
        assert PAT_2 not in text
        assert "personal_access_token" not in response.json()


def test_validate_marks_rate_limit_as_error_without_removing_others(
    client: TestClient, mock_validate: AsyncMock
) -> None:
    mock_validate.side_effect = [
        _result(ORG_A),
        _result(ORG_B, login="hubot"),
        GitHubRateLimitError(),
    ]
    client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_1},
    )
    second = client.post(
        "/api/v1/integrations/github/connect",
        json={"personal_access_token": PAT_2},
    )
    id_b = next(
        item["connection_id"]
        for item in second.json()["connections"]
        if item["organisation"] == ORG_B
    )
    result = client.post(f"/api/v1/integrations/github/connections/{id_b}/validate")
    assert result.status_code == 200
    assert result.json()["valid"] is False
    assert result.json()["status"] == "error"

    status = client.get("/api/v1/integrations/github/status").json()
    assert len(status["connections"]) == 2
    assert status["connected"] is True
