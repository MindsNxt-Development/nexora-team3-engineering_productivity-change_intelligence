"""Hybrid Phase 6 — end-to-end validation (offline + optional live GitHub).

Offline tests always run: fail-closed hybrid, mock regression catalogue, and
conservative Checks permission messaging.

Live tests require ``CI_HYBRID_LIVE_VALIDATION=1`` plus a connected PAT and
``CI_HYBRID_REPOSITORY``. They exercise mapped/unmapped PRs through Modules 1–12.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.change_intelligence.api.dependencies import (
    get_mapping_review_store,
    reset_mapping_review_store_for_tests,
)
from app.change_intelligence.providers.data_mode import create_providers_for_data_mode
from app.change_intelligence.providers.e2e_checkout_fixture import (
    CATALOG_PULL_REQUEST_NUMBERS,
    TASK_ID as E2E_TASK_ID,
)
from app.change_intelligence.providers.github_live import LivePullRequestProvider
from app.change_intelligence.providers.github_live_checks import (
    LiveContinuousIntegrationProvider,
)
from app.change_intelligence.providers.github_live_mapping import repository_id_for
from app.change_intelligence.providers.github_live_snapshot import (
    LiveRepositorySnapshotProvider,
)
from app.change_intelligence.providers.hybrid_mapping import HybridMappedProjectTaskProvider
from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError
from app.change_intelligence.schemas.ci_validation import (
    ContinuousIntegrationValidationAvailability,
)
from app.change_intelligence.schemas.context import ResolutionStatus
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.poc_dashboard import (
    build_poc_dashboard,
    clear_poc_dashboard_cache,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings
from app.core.exceptions import GitHubPermissionError
from app.main import app
from app.services.github_integration_service import GitHubIntegrationService

_LIVE_ENABLED = os.environ.get("CI_HYBRID_LIVE_VALIDATION", "").strip() == "1"
_LIVE_REPO = os.environ.get(
    "CI_HYBRID_REPOSITORY", "indiacollab/india-collaboration-backend"
).strip()
_MAPPED_PR = int(os.environ.get("CI_HYBRID_LIVE_MAPPED_PR", "31"))
_UNMAPPED_PR = int(os.environ.get("CI_HYBRID_LIVE_UNMAPPED_PR", "5"))
_MAPPED_TASK = os.environ.get("CI_HYBRID_LIVE_TASK_ID", E2E_TASK_ID).strip()


@pytest.fixture(autouse=True)
def _clear_caches():
    get_settings.cache_clear()
    clear_poc_dashboard_cache()
    yield
    get_settings.cache_clear()
    clear_poc_dashboard_cache()


def test_check_runs_403_mentions_checks_read_not_members(tmp_path: Path) -> None:
    """Defect found in Phase 6: Checks 403 used the generic Members: Read message."""
    settings = Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "registry.enc"),
        github_api_base_url="https://api.github.test",
    )
    client = GitHubClient(settings, token="tok", organisation="acme")
    response = httpx.Response(
        403,
        request=httpx.Request(
            "GET",
            "https://api.github.test/repos/acme/r/commits/abc/check-runs",
        ),
        json={"message": "Resource not accessible by personal access token"},
    )
    with pytest.raises(GitHubPermissionError, match="Checks: Read") as exc_info:
        client._raise_for_status(
            response,
            path="/repos/acme/r/commits/abc/check-runs",
        )
    assert "Members: Read" not in str(exc_info.value)


def test_hybrid_never_falls_back_to_mock_github_when_misconfigured() -> None:
    settings = Settings(ci_data_mode="hybrid", ci_hybrid_repository="")
    with pytest.raises(HybridConfigurationError, match="CI_HYBRID_REPOSITORY"):
        create_providers_for_data_mode("hybrid", world="poc", settings=settings)

    settings = Settings(
        ci_data_mode="hybrid",
        ci_hybrid_repository="indiacollab/india-collaboration-backend",
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(Path("/tmp/nexora-missing-github.enc")),
    )
    with pytest.raises(HybridConfigurationError):
        create_providers_for_data_mode(
            "hybrid", world="poc", settings=settings, github_client=None
        )


def test_mock_mode_catalog_pr88_to_pr91_unchanged() -> None:
    """Point 8 — mock catalogue identity stays PR88–PR91."""
    assert set(CATALOG_PULL_REQUEST_NUMBERS) == {88, 89, 90, 91}


@pytest.mark.asyncio
async def test_mock_dashboard_still_lists_checkout_catalogue() -> None:
    dashboard = await build_poc_dashboard(data_mode="mock")
    assert dashboard.data_mode == "mock"
    assert dashboard.source_provenance is not None
    assert dashboard.source_provenance.github == "mock"
    assert {row.pull_request_number for row in dashboard.pull_requests} == {
        88,
        89,
        90,
        91,
    }
    assert dashboard.selection is not None
    assert "shopcore/checkout" in dashboard.selection.available_repositories


def test_dashboard_route_hybrid_missing_repo_returns_422(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CI_DATA_MODE", "hybrid")
    monkeypatch.setenv("CI_HYBRID_REPOSITORY", "")
    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("CREDENTIALS_FILE_PATH", str(tmp_path / "missing.enc"))
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "memory")
    get_settings.cache_clear()
    store = reset_mapping_review_store_for_tests()
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    client = TestClient(app)
    try:
        response = client.get("/api/v1/change-intelligence/poc/dashboard")
        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "ci_hybrid_misconfigured"
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()


@pytest.mark.skipif(
    not _LIVE_ENABLED,
    reason="Set CI_HYBRID_LIVE_VALIDATION=1 to run live private-repo hybrid validation.",
)
@pytest.mark.asyncio
async def test_live_hybrid_mapped_and_unmapped_prs_through_modules_1_to_12() -> None:
    """Live private-repo validation for Phase 6 points 1–6."""
    get_settings.cache_clear()
    base = get_settings()
    if not GitHubIntegrationService(base).get_status().connected:
        pytest.skip("GitHub organisation is not connected.")

    mapping_json = f'{{"{_LIVE_REPO}#{_MAPPED_PR}":"{_MAPPED_TASK}"}}'
    settings = base.model_copy(
        update={
            "ci_data_mode": "hybrid",
            "ci_hybrid_repository": _LIVE_REPO,
            "ci_hybrid_pr_task_map": mapping_json,
        }
    )
    from app.change_intelligence.providers.hybrid_runtime import (
        require_hybrid_github_client,
    )

    try:
        client = require_hybrid_github_client(settings)
    except HybridConfigurationError as exc:
        pytest.skip(f"Hybrid GitHub credentials unavailable: {exc}")
    try:
        providers, provenance = create_providers_for_data_mode(
            "hybrid",
            world="poc",
            settings=settings,
            github_client=client,
        )
        assert provenance.github == "live"
        assert provenance.team1 == "mock"
        assert provenance.team2 == "mock"
        assert isinstance(providers.pull_request, LivePullRequestProvider)
        assert isinstance(providers.repository_snapshot, LiveRepositorySnapshotProvider)
        assert isinstance(
            providers.continuous_integration, LiveContinuousIntegrationProvider
        )
        assert isinstance(providers.project_task, HybridMappedProjectTaskProvider)

        repo_id = repository_id_for(_LIVE_REPO)

        mapped_resolution = await providers.project_task.resolve_task_for_pull_request(
            repo_id, _MAPPED_PR
        )
        assert mapped_resolution.status == ResolutionStatus.RESOLVED
        assert mapped_resolution.source_id == _MAPPED_TASK
        assert mapped_resolution.value is not None
        assert mapped_resolution.value.task_id == _MAPPED_TASK

        unmapped_resolution = await providers.project_task.resolve_task_for_pull_request(
            repo_id, _UNMAPPED_PR
        )
        assert unmapped_resolution.status == ResolutionStatus.MISSING
        assert unmapped_resolution.value is None
        assert unmapped_resolution.source_id is None

        mapped_bundle = await providers.pull_request.get_pull_request_bundle(
            repo_id, _MAPPED_PR
        )
        unmapped_bundle = await providers.pull_request.get_pull_request_bundle(
            repo_id, _UNMAPPED_PR
        )
        assert mapped_bundle is not None
        assert unmapped_bundle is not None
        assert mapped_bundle.changed_files, "mapped PR must expose live diff files"
        assert unmapped_bundle.changed_files, "unmapped PR must expose live diff files"

        # Checks may be permission-denied — must stay unavailable, never invent pass.
        checks = await providers.continuous_integration.get_validation_for_pull_request(
            repo_id,
            _MAPPED_PR,
            expected_commit_sha=mapped_bundle.head.commit_sha,
        )
        assert checks.availability in {
            ContinuousIntegrationValidationAvailability.AVAILABLE,
            ContinuousIntegrationValidationAvailability.PARTIAL,
            ContinuousIntegrationValidationAvailability.UNAVAILABLE,
        }
        if checks.availability == ContinuousIntegrationValidationAvailability.UNAVAILABLE:
            assert any(
                "must not be treated as passing" in item.lower()
                for item in checks.limitations
            )

        from app.change_intelligence.services import acceptance_pipeline as ap_mod
        from app.change_intelligence.services import poc_dashboard as dash_mod

        original_ap_get = ap_mod.get_settings
        original_dash_get = dash_mod.get_settings
        ap_mod.get_settings = lambda: settings  # type: ignore[assignment]
        dash_mod.get_settings = lambda: settings  # type: ignore[assignment]
        try:
            pipeline = create_acceptance_pipeline(
                data_mode="hybrid",
                github_client=client,
            )
            mapped_result = await pipeline.run(
                AcceptancePipelineRequest(
                    repository_id=repo_id,
                    pull_request_number=_MAPPED_PR,
                    pull_request_id=mapped_bundle.pull_request.pull_request_id,
                    base_revision=mapped_bundle.base.commit_sha,
                    head_revision=mapped_bundle.head.commit_sha,
                )
            )
            unmapped_result = await pipeline.run(
                AcceptancePipelineRequest(
                    repository_id=repo_id,
                    pull_request_number=_UNMAPPED_PR,
                    pull_request_id=unmapped_bundle.pull_request.pull_request_id,
                    base_revision=unmapped_bundle.base.commit_sha,
                    head_revision=unmapped_bundle.head.commit_sha,
                )
            )

            assert mapped_result.context is not None
            assert mapped_result.context.task is not None
            assert mapped_result.context.task.task_id == _MAPPED_TASK
            assert mapped_result.context.task_association is not None
            assert mapped_result.context.task_association.method.value != "none"

            assert unmapped_result.context is not None
            assert unmapped_result.context.task is None
            assert unmapped_result.context.task_association is not None
            assert unmapped_result.context.task_association.method.value == "none"
            assert unmapped_result.context.task_association.status.value == "missing"

            # Modules 5–12 produce structured output grounded in live evidence.
            assert mapped_result.code_change is not None
            assert mapped_result.impact is not None
            assert mapped_result.risk is not None
            assert mapped_result.tests is not None
            assert mapped_result.validation is not None
            assert mapped_result.readiness is not None
            assert mapped_result.snapshot is not None
            assert mapped_result.snapshot.report_sections

            assert unmapped_result.code_change is not None
            assert unmapped_result.impact is not None
            assert unmapped_result.risk is not None
            assert unmapped_result.validation is not None
            assert unmapped_result.readiness is not None
            assert unmapped_result.snapshot is not None

            dashboard = await build_poc_dashboard(
                data_mode="hybrid",
                github_client=client,
                pull_request_number=_MAPPED_PR,
            )
            assert dashboard.data_mode == "hybrid"
            assert dashboard.source_provenance is not None
            assert dashboard.source_provenance.github == "live"
            assert dashboard.source_provenance.hybrid_repository == _LIVE_REPO
            assert dashboard.selection is not None
            assert dashboard.selection.repository == _LIVE_REPO
            assert _MAPPED_PR in dashboard.selection.available_pull_request_numbers
            assert dashboard.evidence_limitations
            assert any("live" in item.lower() for item in dashboard.evidence_limitations)
            assert len(dashboard.pull_requests) == 1
            assert dashboard.pull_requests[0].pull_request_number == _MAPPED_PR
            assert dashboard.pull_requests[0].task.task_id == _MAPPED_TASK
            assert dashboard.pull_requests[0].task.explicit_mapping is True
        finally:
            ap_mod.get_settings = original_ap_get  # type: ignore[assignment]
            dash_mod.get_settings = original_dash_get  # type: ignore[assignment]
            get_settings.cache_clear()
    finally:
        await client.aclose()


@pytest.mark.skipif(
    not _LIVE_ENABLED,
    reason="Set CI_HYBRID_LIVE_VALIDATION=1 to run live private-repo hybrid validation.",
)
@pytest.mark.asyncio
async def test_live_hybrid_checks_permission_denied_is_conservative() -> None:
    """When Checks: Read is missing, evidence is unavailable — never invented pass."""
    get_settings.cache_clear()
    settings = get_settings().model_copy(
        update={
            "ci_data_mode": "hybrid",
            "ci_hybrid_repository": _LIVE_REPO,
            "ci_hybrid_pr_task_map": "{}",
        }
    )
    if not GitHubIntegrationService(settings).get_status().connected:
        pytest.skip("GitHub organisation is not connected.")
    client = GitHubIntegrationService(settings).build_client()
    try:
        providers, _ = create_providers_for_data_mode(
            "hybrid", world="poc", settings=settings, github_client=client
        )
        repo_id = repository_id_for(_LIVE_REPO)
        bundle = await providers.pull_request.get_pull_request_bundle(
            repo_id, _MAPPED_PR
        )
        assert bundle is not None
        # Force permission-denied path if live PAT lacks Checks: Read.
        providers.continuous_integration._client.list_check_runs_for_ref = AsyncMock(  # noqa: SLF001
            side_effect=GitHubPermissionError(
                "GitHub token lacks repository Checks: Read permission required "
                "to retrieve check runs for CI validation evidence."
            )
        )
        result = await providers.continuous_integration.get_validation_for_revision(
            repo_id, bundle.head.commit_sha
        )
        assert (
            result.availability
            == ContinuousIntegrationValidationAvailability.UNAVAILABLE
        )
        assert result.checks == [] or all(
            getattr(getattr(check, "status", None), "value", None) != "passed"
            for check in result.checks
        )
        assert any(
            "must not be treated as passing" in item.lower()
            for item in result.limitations
        )
    finally:
        await client.aclose()
