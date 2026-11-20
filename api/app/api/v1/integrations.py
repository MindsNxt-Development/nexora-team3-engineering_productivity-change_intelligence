"""GitHub organisation connection endpoints (multi-PAT)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.dependencies import github_integration_service
from app.schemas.github import (
    GitHubConnectionsResponse,
    GitHubConnectRequest,
    GitHubStatusResponse,
    GitHubValidateRequest,
    GitHubValidationResponse,
)
from app.services.github_integration_service import GitHubIntegrationService

router = APIRouter(prefix="/integrations/github", tags=["github-integration"])


@router.get("/status", response_model=GitHubStatusResponse)
async def github_status(
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubStatusResponse:
    return service.get_status()


@router.get("/connections", response_model=GitHubConnectionsResponse)
async def github_list_connections(
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubConnectionsResponse:
    return service.list_connections()


@router.post(
    "/connect",
    response_model=GitHubStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def github_connect(
    payload: GitHubConnectRequest,
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubStatusResponse:
    """Connect the first PAT, or add another PAT without replacing existing ones."""
    return await service.connect(payload)


@router.post("/validate", response_model=GitHubValidationResponse)
async def github_validate(
    payload: GitHubValidateRequest | None = None,
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubValidationResponse:
    return await service.validate(payload)


@router.post(
    "/connections/{connection_id}/validate",
    response_model=GitHubValidationResponse,
)
async def github_validate_connection(
    connection_id: str,
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubValidationResponse:
    return await service.validate_connection(connection_id)


@router.delete(
    "/connections/{connection_id}",
    response_model=GitHubStatusResponse,
)
async def github_disconnect_connection(
    connection_id: str,
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubStatusResponse:
    """Disconnect a single PAT; other connections remain intact."""
    return await service.disconnect_connection(connection_id)


@router.delete("/disconnect", response_model=GitHubStatusResponse)
async def github_disconnect(
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubStatusResponse:
    """Disconnect all stored GitHub PATs (legacy behaviour)."""
    return await service.disconnect()
