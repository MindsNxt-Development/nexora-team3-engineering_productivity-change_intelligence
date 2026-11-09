"""Shared pytest fixtures for Module 1 Phase 1."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.dependencies import settings_dependency
from app.main import app
from app.services.credential_store import CredentialStore
from app.services.github_integration_service import GitHubIntegrationService


@pytest.fixture(autouse=True)
def clear_settings_cache() -> None:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
    app.dependency_overrides.clear()


@pytest.fixture
def encryption_key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def credentials_file(tmp_path: Path) -> Path:
    return tmp_path / "github_connection.enc"


@pytest.fixture
def settings(encryption_key: str, credentials_file: Path) -> Settings:
    return Settings(
        credentials_encryption_key=encryption_key,
        credentials_file_path=str(credentials_file),
        github_api_timeout_seconds=5.0,
        github_api_base_url="https://api.github.com",
    )


@pytest.fixture
def store(settings: Settings) -> CredentialStore:
    return CredentialStore(settings)


@pytest.fixture
def service(settings: Settings, store: CredentialStore) -> GitHubIntegrationService:
    return GitHubIntegrationService(settings, store)


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app.dependency_overrides[settings_dependency] = lambda: settings
    return TestClient(app)
