"""Live GitHub Checks CI adapter tests (mocked GitHubClient)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from app.change_intelligence.providers.data_mode import create_hybrid_providers
from app.change_intelligence.providers.github_live_checks import (
    LiveContinuousIntegrationProvider,
    normalize_check_status,
)
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationCheckStatus,
    ContinuousIntegrationValidationAvailability,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.exceptions import GitHubPermissionError, NotFoundError


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        github_api_base_url="https://api.github.test",
        ci_hybrid_repository="acme/checkout",
    )


@pytest.fixture
def github_client(settings: Settings) -> GitHubClient:
    return GitHubClient(settings, token="tok", organisation="acme")


@pytest.mark.parametrize(
    "status,conclusion,expected",
    [
        ("completed", "success", ContinuousIntegrationCheckStatus.PASSED),
        ("completed", "failure", ContinuousIntegrationCheckStatus.FAILED),
        ("completed", "timed_out", ContinuousIntegrationCheckStatus.FAILED),
        ("in_progress", None, ContinuousIntegrationCheckStatus.PENDING),
        ("queued", None, ContinuousIntegrationCheckStatus.PENDING),
        ("completed", "cancelled", ContinuousIntegrationCheckStatus.CANCELLED),
        ("completed", "skipped", ContinuousIntegrationCheckStatus.SKIPPED),
        ("completed", None, ContinuousIntegrationCheckStatus.MISSING),
        ("completed", "weird", ContinuousIntegrationCheckStatus.MISSING),
    ],
)
def test_normalize_check_status(status, conclusion, expected) -> None:
    assert normalize_check_status(status=status, conclusion=conclusion) == expected


@pytest.mark.asyncio
async def test_validation_maps_passed_failed_pending_checks(
    github_client: GitHubClient,
) -> None:
    provider = LiveContinuousIntegrationProvider(github_client)
    head = "f" * 40
    github_client.list_check_runs_for_ref = AsyncMock(
        return_value=(
            [
                {
                    "id": 1,
                    "name": "unit",
                    "status": "completed",
                    "conclusion": "success",
                    "head_sha": head,
                    "html_url": "https://example.test/1",
                    "completed_at": "2026-03-01T12:00:00Z",
                    "app": {"name": "CI"},
                },
                {
                    "id": 2,
                    "name": "lint",
                    "status": "completed",
                    "conclusion": "failure",
                    "head_sha": head,
                    "html_url": "https://example.test/2",
                    "completed_at": "2026-03-01T12:01:00Z",
                    "app": {"name": "CI"},
                },
                {
                    "id": 3,
                    "name": "e2e",
                    "status": "in_progress",
                    "conclusion": None,
                    "head_sha": head,
                    "html_url": "https://example.test/3",
                    "app": {"name": "CI"},
                },
            ],
            False,
            3,
        )
    )

    result = await provider.get_validation_for_revision(
        "github:repository:acme/checkout", head
    )
    by_name = {item.name: item for item in result.checks}
    assert by_name["unit"].status == ContinuousIntegrationCheckStatus.PASSED
    assert by_name["lint"].status == ContinuousIntegrationCheckStatus.FAILED
    assert by_name["e2e"].status == ContinuousIntegrationCheckStatus.PENDING
    assert result.required_checks_configured is False
    assert result.availability == ContinuousIntegrationValidationAvailability.AVAILABLE
    assert any("required-check" in item.lower() for item in result.limitations)


@pytest.mark.asyncio
async def test_empty_checks_are_partial_not_passing(
    github_client: GitHubClient,
) -> None:
    provider = LiveContinuousIntegrationProvider(github_client)
    github_client.list_check_runs_for_ref = AsyncMock(return_value=([], False, 0))
    result = await provider.get_validation_for_revision("acme/checkout", "a" * 40)
    assert result.availability == ContinuousIntegrationValidationAvailability.PARTIAL
    assert result.checks == []
    assert "not be treated as passing" in result.explanation.lower()


@pytest.mark.asyncio
async def test_permission_denied_is_unavailable_not_passing(
    github_client: GitHubClient,
) -> None:
    provider = LiveContinuousIntegrationProvider(github_client)
    github_client.list_check_runs_for_ref = AsyncMock(
        side_effect=GitHubPermissionError("Checks: Read required")
    )
    result = await provider.get_validation_for_revision("acme/checkout", "b" * 40)
    assert (
        result.availability
        == ContinuousIntegrationValidationAvailability.UNAVAILABLE
    )
    assert result.checks == []
    assert any("must not be treated as passing" in item.lower() for item in result.limitations)


@pytest.mark.asyncio
async def test_not_found_is_unavailable(github_client: GitHubClient) -> None:
    provider = LiveContinuousIntegrationProvider(github_client)
    github_client.list_check_runs_for_ref = AsyncMock(
        side_effect=NotFoundError("Check runs were not found")
    )
    result = await provider.get_validation_for_pull_request(
        "github:repository:acme/checkout",
        9,
        expected_commit_sha="c" * 40,
    )
    assert (
        result.availability
        == ContinuousIntegrationValidationAvailability.UNAVAILABLE
    )
    assert result.pull_request_number == 9


@pytest.mark.asyncio
async def test_pull_request_validation_loads_head_when_needed(
    github_client: GitHubClient,
) -> None:
    provider = LiveContinuousIntegrationProvider(github_client)
    head = "d" * 40
    github_client.get_pull_request = AsyncMock(
        return_value={"number": 5, "head": {"sha": head}}
    )
    github_client.list_check_runs_for_ref = AsyncMock(
        return_value=(
            [
                {
                    "id": 9,
                    "name": "build",
                    "status": "completed",
                    "conclusion": "success",
                    "head_sha": head,
                }
            ],
            False,
            1,
        )
    )
    result = await provider.get_validation_for_pull_request(
        "acme/checkout", 5, expected_commit_sha=None
    )
    assert result.pull_request_number == 5
    assert result.head_commit_sha == head
    assert result.checks[0].status == ContinuousIntegrationCheckStatus.PASSED
    github_client.list_check_runs_for_ref.assert_awaited()


def test_hybrid_wires_live_checks_when_client_present(
    github_client: GitHubClient, settings: Settings
) -> None:
    providers = create_hybrid_providers(
        world="unit", github_client=github_client, settings=settings
    )
    assert isinstance(
        providers.continuous_integration, LiveContinuousIntegrationProvider
    )


def test_hybrid_without_client_does_not_fall_back_to_mock_checks(
    settings: Settings,
) -> None:
    from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError

    with pytest.raises(HybridConfigurationError, match="no mock GitHub fallback"):
        create_hybrid_providers(world="unit", settings=settings, github_client=None)


def test_passed_is_never_default_for_unknown_conclusion() -> None:
    assert (
        normalize_check_status(status="completed", conclusion="mystery")
        == ContinuousIntegrationCheckStatus.MISSING
    )
