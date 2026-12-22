"""Shared pytest fixtures for Module 1 Phase 1."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.db.session import shutdown_db
from app.dependencies import settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore
from app.services.github_integration_service import GitHubIntegrationService


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
    app.dependency_overrides.clear()
    shutdown_db()


@pytest.fixture(autouse=True)
def isolate_analytics_mode_from_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    """api/.env is a developer runtime file; tests must not inherit its cutover flags."""
    monkeypatch.setenv("ANALYTICS_READ_FROM_SQLITE", "false")
    monkeypatch.setenv("ANALYTICS_SQLITE_REPOSITORY_ALLOWLIST", "")
    monkeypatch.setenv("ANALYTICS_SQLITE_ORGANISATION_ALLOWLIST", "")
    monkeypatch.setenv("NVIDIA_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("CI_DATA_MODE", "mock")
    monkeypatch.setenv("CI_TASK_PROVIDER", "mock")
    # Existing suites assert scope behaviour and scripted model call counts.
    # Cross-task tests enable the stage explicitly.
    monkeypatch.setenv("CROSS_TASK_IMPACT_ENABLED", "false")


@pytest.fixture
def encryption_key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def credentials_file(tmp_path: Path) -> Path:
    return tmp_path / "github_connection.enc"


@pytest.fixture
def settings(encryption_key: str, credentials_file: Path, tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=encryption_key,
        credentials_file_path=str(credentials_file),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        database_file_path=str(tmp_path / "nexora.db"),
        github_api_timeout_seconds=5.0,
        github_api_base_url="https://api.github.com",
        nvidia_api_key="",
        nvidia_api_timeout_seconds=120.0,
        nvidia_health_timeout_seconds=20.0,
    )


@pytest.fixture
def store(settings: Settings) -> CredentialStore:
    return CredentialStore(settings)


@pytest.fixture
def service(settings: Settings, store: CredentialStore) -> GitHubIntegrationService:
    return GitHubIntegrationService(settings, store)


@pytest.fixture
def client(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """HTTP client with lifespan so SQLite init uses the test database path."""
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    app.dependency_overrides[settings_dependency] = lambda: settings
    with TestClient(app) as test_client:
        # Tests do not auto-run Alembic; create current metadata for write-through.
        from app.db import models as _db_models  # noqa: F401
        from app.db.base import Base
        from app.db.session import get_engine

        Base.metadata.create_all(bind=get_engine())
        yield test_client
