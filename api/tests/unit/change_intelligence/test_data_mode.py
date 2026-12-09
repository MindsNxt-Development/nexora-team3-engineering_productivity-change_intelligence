"""Hybrid POC — data-mode config and fail-closed provider selection."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.change_intelligence.api.dependencies import (
    build_change_intelligence_providers,
    get_change_intelligence_providers,
    get_mapping_review_store,
    reset_mapping_review_store_for_tests,
)
from app.change_intelligence.providers.data_mode import (
    create_hybrid_providers,
    create_mock_mode_providers,
    create_providers_for_data_mode,
    data_source_label,
    describe_data_mode,
    parse_request_ci_data_mode,
    resolve_ci_data_mode,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    CATALOG_PULL_REQUEST_NUMBERS,
    PULL_REQUEST_NUMBER,
    REPOSITORY_ID,
    build_checkout_source_records,
    pull_request_id_for,
)
from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.services.poc_dashboard import (
    build_poc_dashboard,
    clear_poc_dashboard_cache,
)
from app.core.config import Settings, get_settings
from app.main import app


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    clear_poc_dashboard_cache()
    yield
    get_settings.cache_clear()
    clear_poc_dashboard_cache()


def test_resolved_ci_data_mode_defaults_to_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    # Ignore api/.env so a local hybrid override cannot mask the field default.
    monkeypatch.delenv("CI_DATA_MODE", raising=False)
    get_settings.cache_clear()
    settings = Settings(_env_file=None)
    assert settings.resolved_ci_data_mode == "mock"
    assert resolve_ci_data_mode(settings) == "mock"


@pytest.mark.parametrize("raw,expected", [("mock", "mock"), ("HYBRID", "hybrid"), (" Hybrid ", "hybrid")])
def test_resolved_ci_data_mode_accepts_mock_and_hybrid(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: str
) -> None:
    monkeypatch.setenv("CI_DATA_MODE", raw)
    get_settings.cache_clear()
    assert get_settings().resolved_ci_data_mode == expected


def test_resolved_ci_data_mode_rejects_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI_DATA_MODE", "live")
    get_settings.cache_clear()
    with pytest.raises(ValueError, match="CI_DATA_MODE"):
        _ = get_settings().resolved_ci_data_mode


def test_parse_request_ci_data_mode_falls_back_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CI_DATA_MODE", "hybrid")
    get_settings.cache_clear()
    assert parse_request_ci_data_mode(None) == "hybrid"
    assert parse_request_ci_data_mode("  ") == "hybrid"
    assert parse_request_ci_data_mode("mock") == "mock"
    assert parse_request_ci_data_mode("HYBRID") == "hybrid"
    with pytest.raises(ValueError, match="data_mode"):
        parse_request_ci_data_mode("live")


def test_dashboard_request_data_mode_selects_mock_without_mutating_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CI_DATA_MODE", "hybrid")
    get_settings.cache_clear()
    clear_poc_dashboard_cache()
    assert get_settings().resolved_ci_data_mode == "hybrid"
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/change-intelligence/poc/dashboard",
            params={"data_mode": "mock", "refresh": "true"},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["data_mode"] == "mock"
    numbers = {item["pull_request_number"] for item in body["pull_requests"]}
    assert numbers == {88, 89, 90, 91}
    # Process settings remain hybrid; only the request used mock.
    assert get_settings().resolved_ci_data_mode == "hybrid"


def test_dashboard_rejects_invalid_request_data_mode() -> None:
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/change-intelligence/poc/dashboard",
            params={"data_mode": "live"},
        )
    assert response.status_code == 422


def test_describe_data_mode_marks_github_not_live_when_flag_false() -> None:
    provenance = describe_data_mode("hybrid", world="poc", hybrid_repository="acme/test")
    assert provenance.data_mode == "hybrid"
    assert provenance.team1 == "mock"
    assert provenance.team2 == "mock"
    assert provenance.github == "mock"
    assert provenance.github_live_ready is False
    assert provenance.hybrid_repository == "acme/test"


def test_create_providers_for_data_mode_mock_unit_matches_unit_fixtures() -> None:
    providers, provenance = create_providers_for_data_mode("mock", world="unit")
    assert provenance.data_mode == "mock"
    assert provenance.provider_world == "unit"
    baseline = create_mock_mode_providers(world="unit")
    assert type(providers.organization) is type(baseline.organization)
    assert type(providers.pull_request) is type(baseline.pull_request)


def test_create_providers_for_data_mode_hybrid_without_client_raises() -> None:
    settings = Settings(
        ci_data_mode="hybrid",
        ci_hybrid_repository="acme/checkout",
    )
    with pytest.raises(HybridConfigurationError, match="live GitHubClient"):
        create_providers_for_data_mode("hybrid", world="poc", settings=settings)


def test_create_hybrid_providers_without_client_raises() -> None:
    settings = Settings(
        ci_data_mode="hybrid",
        ci_hybrid_repository="acme/checkout",
    )
    with pytest.raises(HybridConfigurationError, match="no mock GitHub fallback"):
        create_hybrid_providers(world="poc", settings=settings, github_client=None)


def test_create_providers_for_data_mode_hybrid_without_repository_raises() -> None:
    from unittest.mock import MagicMock

    settings = Settings(ci_data_mode="hybrid", ci_hybrid_repository="")
    with pytest.raises(HybridConfigurationError, match="CI_HYBRID_REPOSITORY"):
        create_providers_for_data_mode(
            "hybrid",
            world="unit",
            settings=settings,
            github_client=MagicMock(),
        )


@pytest.mark.asyncio
async def test_acceptance_pipeline_hybrid_mode_requires_client() -> None:
    records = build_checkout_source_records()
    with pytest.raises(HybridConfigurationError):
        create_acceptance_pipeline(records=records, data_mode="hybrid")


@pytest.mark.asyncio
async def test_acceptance_pipeline_mock_mode_preserves_pr88_catalog() -> None:
    records = build_checkout_source_records()
    pipeline = create_acceptance_pipeline(records=records, data_mode="mock")
    result = await pipeline.run(
        AcceptancePipelineRequest(
            repository_id=REPOSITORY_ID,
            pull_request_number=PULL_REQUEST_NUMBER,
            pull_request_id=pull_request_id_for(PULL_REQUEST_NUMBER),
            base_revision=records.base_revision,
            head_revision=records.pull_requests[PULL_REQUEST_NUMBER].head_revision,
        )
    )
    assert result.context is not None
    assert result.context.pull_request is not None
    assert result.context.pull_request.number == PULL_REQUEST_NUMBER
    assert result.context.task is not None
    assert set(CATALOG_PULL_REQUEST_NUMBERS) == {88, 89, 90, 91}


@pytest.mark.asyncio
async def test_poc_dashboard_exposes_data_mode_and_provenance_for_mock() -> None:
    mock_dashboard = await build_poc_dashboard(data_mode="mock")
    assert mock_dashboard.data_mode == "mock"
    assert mock_dashboard.source_provenance is not None
    assert mock_dashboard.source_provenance.github == "mock"
    assert mock_dashboard.data_source.startswith("Shopcore mock source records")
    assert mock_dashboard.selection is not None
    assert mock_dashboard.selection.available_repositories == ["shopcore/checkout"]
    assert mock_dashboard.evidence_limitations
    assert {row.pull_request_number for row in mock_dashboard.pull_requests} == {
        88,
        89,
        90,
        91,
    }


@pytest.mark.asyncio
async def test_poc_dashboard_hybrid_without_credentials_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Local .env may already have a GitHub connection; force the credential gate.
    def _no_client(*_args, **_kwargs):
        raise HybridConfigurationError(
            "Connect GitHub in Engineering Productivity before enabling CI_DATA_MODE=hybrid."
        )

    monkeypatch.setattr(
        "app.change_intelligence.services.poc_dashboard.require_hybrid_github_client",
        _no_client,
    )
    with pytest.raises(HybridConfigurationError):
        await build_poc_dashboard(data_mode="hybrid")


def test_health_exposes_data_mode_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "memory")
    monkeypatch.delenv("CI_DATABASE_URL", raising=False)
    monkeypatch.setenv("CI_DATA_MODE", "mock")
    get_settings.cache_clear()
    store = reset_mapping_review_store_for_tests()
    app.dependency_overrides[get_change_intelligence_providers] = (
        lambda: build_change_intelligence_providers()
    )
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    client = TestClient(app)
    try:
        response = client.get("/api/v1/change-intelligence/health")
        assert response.status_code == 200
        body = response.json()
        assert body["data_mode"] == "mock"
        assert body["status"] == "ok"
        assert body["source_provenance"]["team1"] == "mock"
        assert body["source_provenance"]["github_live_ready"] is False
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()
        get_settings.cache_clear()


def test_health_hybrid_without_credentials_is_misconfigured(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from cryptography.fernet import Fernet

    monkeypatch.setenv("CI_MAPPING_STORE_BACKEND", "memory")
    monkeypatch.delenv("CI_DATABASE_URL", raising=False)
    monkeypatch.setenv("CI_DATA_MODE", "hybrid")
    monkeypatch.setenv("CI_HYBRID_REPOSITORY", "acme/checkout")
    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("CREDENTIALS_FILE_PATH", str(tmp_path / "missing.enc"))
    get_settings.cache_clear()
    store = reset_mapping_review_store_for_tests()
    app.dependency_overrides[get_mapping_review_store] = lambda: store
    client = TestClient(app)
    try:
        response = client.get("/api/v1/change-intelligence/health")
        assert response.status_code == 200
        body = response.json()
        assert body["data_mode"] == "hybrid"
        assert body["status"] == "misconfigured"
        assert body["hybrid_configuration_error"]
        assert body["source_provenance"]["github_live_ready"] is False
    finally:
        app.dependency_overrides.clear()
        reset_mapping_review_store_for_tests()
        get_settings.cache_clear()


def test_data_source_label_distinguishes_modes() -> None:
    mock_label = data_source_label(describe_data_mode("mock", world="poc"))
    hybrid_label = data_source_label(
        describe_data_mode("hybrid", world="poc", github_live=True)
    )
    assert mock_label != hybrid_label
    assert "Hybrid" in hybrid_label


def test_settings_model_accepts_hybrid_repository_without_enforcing_live() -> None:
    settings = Settings(ci_data_mode="hybrid", ci_hybrid_repository="org/private-test")
    assert settings.resolved_ci_data_mode == "hybrid"
    assert settings.ci_hybrid_repository == "org/private-test"
