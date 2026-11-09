"""FastAPI dependency providers for Module 1."""

from __future__ import annotations

from fastapi import Depends

from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings
from app.services.credential_store import CredentialStore
from app.services.github_integration_service import GitHubIntegrationService
from app.services.repository_service import RepositoryService


def settings_dependency() -> Settings:
    return get_settings()


def credential_store(
    settings: Settings = Depends(settings_dependency),
) -> CredentialStore:
    return CredentialStore(settings)


def github_integration_service(
    settings: Settings = Depends(settings_dependency),
) -> GitHubIntegrationService:
    # Store is created lazily inside the service so /status can respond when the
    # encryption key is missing and no credentials file exists.
    return GitHubIntegrationService(settings)


def github_client(
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubClient:
    return service.build_client()


def repository_service(
    client: GitHubClient = Depends(github_client),
) -> RepositoryService:
    return RepositoryService(client)
