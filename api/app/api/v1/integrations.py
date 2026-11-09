"""GitHub organisation connection endpoints (Module 1 – Phase 1)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.dependencies import github_integration_service
from app.schemas.github import (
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


@router.post(
    "/connect",
    response_model=GitHubStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def github_connect(
    payload: GitHubConnectRequest,
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubStatusResponse:
    return await service.connect(payload)


@router.post("/validate", response_model=GitHubValidationResponse)
async def github_validate(
    payload: GitHubValidateRequest | None = None,
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubValidationResponse:
    return await service.validate(payload)


@router.delete("/disconnect", response_model=GitHubStatusResponse)
async def github_disconnect(
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> GitHubStatusResponse:
    return await service.disconnect()
