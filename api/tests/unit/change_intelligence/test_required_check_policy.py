"""Required checks: configured list, else branch protection, else all reported."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet

from app.change_intelligence.providers.github_live_checks import (
    ALL_REPORTED_NOTE,
    LiveContinuousIntegrationProvider,
    parse_required_checks,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckRequirement,
    ContinuousIntegrationRequirementProvenance,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubPermissionError, NotFoundError

_HEAD = "f" * 40
_REPO = "github:repository:acme/checkout"


@pytest.fixture
def client(tmp_path: Path) -> GitHubClient:
    settings = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_base_url="https://api.github.test",
        ci_hybrid_repository="acme/checkout",
    )
    github = GitHubClient(settings, token="tok", organisation="acme")
    github.get_pull_request = AsyncMock(
        return_value={"head": {"sha": _HEAD}, "base": {"ref": "main"}}
    )
    github.list_check_runs_for_ref = AsyncMock(
        return_value=(
            [
                {"id": 1, "name": "unit", "status": "completed", "conclusion": "success", "head_sha": _HEAD},
                {"id": 2, "name": "lint", "status": "completed", "conclusion": "failure", "head_sha": _HEAD},
            ],
            False,
            2,
        )
    )
    return github


def _requirements(result) -> dict[str, tuple[str, str]]:
    return {
        item.name: (item.requirement.value, item.requirement_provenance.value)
        for item in result.checks
    }


def test_parse_required_checks() -> None:
    assert parse_required_checks(" unit, lint ,,unit ") == ["unit", "lint"]
    assert parse_required_checks("") == []
    assert parse_required_checks(None) == []


@pytest.mark.asyncio
async def test_configured_list_wins(client: GitHubClient) -> None:
    client.get_branch_required_checks = AsyncMock(return_value=["lint"])
    provider = LiveContinuousIntegrationProvider(client, required_checks=["unit"])
    result = await provider.get_validation_for_pull_request(_REPO, 7)
    assert result.required_checks_configured is True
    assert result.required_check_names == ["unit"]
    assert _requirements(result) == {
        "unit": ("required", "configured_list"),
        "lint": ("optional", "configured_list"),
    }
    client.get_branch_required_checks.assert_not_awaited()
    assert not any("not fetched" in item for item in result.limitations)


@pytest.mark.asyncio
async def test_branch_protection_is_read_when_nothing_is_configured(
    client: GitHubClient,
) -> None:
    client.get_branch_required_checks = AsyncMock(return_value=["lint"])
    result = await LiveContinuousIntegrationProvider(client).get_validation_for_pull_request(
        _REPO, 7
    )
    client.get_branch_required_checks.assert_awaited_once_with("acme", "checkout", "main")
    assert result.required_checks_configured is True
    assert result.required_check_names == ["lint"]
    assert _requirements(result)["lint"] == ("required", "branch_protection")
    assert any("main branch protection" in item for item in result.limitations)


@pytest.mark.parametrize("protected", [None, []])
@pytest.mark.asyncio
async def test_without_configuration_all_reported_checks_are_required(
    client: GitHubClient, protected
) -> None:
    client.get_branch_required_checks = AsyncMock(return_value=protected)
    result = await LiveContinuousIntegrationProvider(client).get_validation_for_pull_request(
        _REPO, 7
    )
    assert result.required_checks_configured is True
    assert sorted(result.required_check_names) == ["lint", "unit"]
    assert {value for value in _requirements(result).values()} == {
        (
            ContinuousIntegrationCheckRequirement.REQUIRED.value,
            ContinuousIntegrationRequirementProvenance.ALL_REPORTED.value,
        )
    }
    assert ALL_REPORTED_NOTE in result.limitations
    assert not any("Required-check configuration not" in item for item in result.limitations)


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    return response


@pytest.mark.asyncio
async def test_client_reads_classic_protection_and_rulesets(client: GitHubClient) -> None:
    client.request = AsyncMock(
        side_effect=[
            _response(
                {
                    "protection": {
                        "required_status_checks": {
                            "contexts": ["unit"],
                            "checks": [{"context": "lint", "app_id": 1}],
                        }
                    }
                }
            ),
            _response(
                [
                    {"type": "pull_request"},
                    {
                        "type": "required_status_checks",
                        "parameters": {"required_status_checks": [{"context": "e2e"}]},
                    },
                ]
            ),
        ]
    )
    assert await client.get_branch_required_checks("acme", "checkout", "main") == [
        "unit",
        "lint",
        "e2e",
    ]


@pytest.mark.asyncio
async def test_client_returns_none_when_protection_cannot_be_read(
    client: GitHubClient,
) -> None:
    client.request = AsyncMock(
        side_effect=[GitHubPermissionError("no admin"), NotFoundError("no rules")]
    )
    assert await client.get_branch_required_checks("acme", "checkout", "main") is None
