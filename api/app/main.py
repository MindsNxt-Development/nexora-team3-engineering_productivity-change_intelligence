"""FastAPI application entry point for Module 1."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.change_intelligence.core.errors import (
    ChangeIntelligenceConflictError,
    ChangeIntelligenceNotFoundError,
    ChangeIntelligenceProviderUnavailable,
    ChangeIntelligenceValidationError,
)
from app.change_intelligence.providers.hybrid_runtime import HybridConfigurationError
from app.change_intelligence.persistence.db import (
    ChangeIntelligenceDatabaseError,
    init_ci_db,
    shutdown_ci_db,
)
from app.core.config import get_settings
from app.core.exceptions import (
    AppError,
    CredentialEncryptionError,
    CredentialStoreError,
    GitHubAPIError,
    GitHubAuthError,
    GitHubNoEligibleOrganisationError,
    GitHubNotConnectedError,
    GitHubOrganisationNotFoundError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubTimeoutError,
    GitHubUnavailableError,
    GitHubValidationError,
    NotFoundError,
)
from app.db import init_db, shutdown_db

settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialise EP SQLite and optional CI PostgreSQL; dispose on shutdown."""
    resolved = get_settings()
    init_db(resolved)
    if resolved.resolved_ci_mapping_store_backend == "postgresql":
        init_ci_db(resolved)
    try:
        yield
    finally:
        shutdown_ci_db()
        shutdown_db()


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description=(
        "Nexora Team 3 API — Module 1 GitHub engineering data, "
        "Module 2 live PR workflow analytics, and "
        "Module 3 Phase 3a GitHub Actions deployment events."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_prefix)


@app.exception_handler(ChangeIntelligenceNotFoundError)
async def change_intelligence_not_found_handler(
    _: Request, exc: ChangeIntelligenceNotFoundError
) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"code": exc.code, "message": exc.message},
    )


@app.exception_handler(ChangeIntelligenceValidationError)
async def change_intelligence_validation_handler(
    _: Request, exc: ChangeIntelligenceValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"code": exc.code, "message": exc.message},
    )


@app.exception_handler(HybridConfigurationError)
async def hybrid_configuration_handler(
    _: Request, exc: HybridConfigurationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"code": exc.code, "message": exc.message},
    )


@app.exception_handler(ChangeIntelligenceConflictError)
async def change_intelligence_conflict_handler(
    _: Request, exc: ChangeIntelligenceConflictError
) -> JSONResponse:
    return JSONResponse(
        status_code=409,
        content={"code": exc.code, "message": exc.message},
    )


@app.exception_handler(ChangeIntelligenceProviderUnavailable)
async def change_intelligence_provider_unavailable_handler(
    _: Request, exc: ChangeIntelligenceProviderUnavailable
) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "code": "ci_provider_unavailable",
            "message": exc.message,
            "provider": exc.provider.value,
        },
    )


@app.exception_handler(ChangeIntelligenceDatabaseError)
async def change_intelligence_database_handler(
    _: Request, exc: ChangeIntelligenceDatabaseError
) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "code": "ci_database_unavailable",
            "message": exc.message,
        },
    )


def _error_body(exc: AppError) -> dict[str, str]:
    return {"code": exc.code, "message": exc.message}


@app.exception_handler(GitHubNotConnectedError)
async def github_not_connected_handler(_: Request, exc: GitHubNotConnectedError) -> JSONResponse:
    return JSONResponse(status_code=400, content=_error_body(exc))


@app.exception_handler(GitHubAuthError)
async def github_auth_handler(_: Request, exc: GitHubAuthError) -> JSONResponse:
    return JSONResponse(status_code=401, content=_error_body(exc))


@app.exception_handler(GitHubPermissionError)
async def github_permission_handler(_: Request, exc: GitHubPermissionError) -> JSONResponse:
    return JSONResponse(status_code=403, content=_error_body(exc))


@app.exception_handler(GitHubOrganisationNotFoundError)
async def github_org_not_found_handler(
    _: Request, exc: GitHubOrganisationNotFoundError
) -> JSONResponse:
    return JSONResponse(status_code=404, content=_error_body(exc))


@app.exception_handler(GitHubNoEligibleOrganisationError)
async def github_no_eligible_org_handler(
    _: Request, exc: GitHubNoEligibleOrganisationError
) -> JSONResponse:
    return JSONResponse(status_code=400, content=_error_body(exc))


@app.exception_handler(GitHubRateLimitError)
async def github_rate_limit_handler(_: Request, exc: GitHubRateLimitError) -> JSONResponse:
    headers: dict[str, str] = {}
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse(status_code=429, content=_error_body(exc), headers=headers)


@app.exception_handler(GitHubTimeoutError)
async def github_timeout_handler(_: Request, exc: GitHubTimeoutError) -> JSONResponse:
    return JSONResponse(status_code=504, content=_error_body(exc))


@app.exception_handler(GitHubUnavailableError)
async def github_unavailable_handler(
    _: Request, exc: GitHubUnavailableError
) -> JSONResponse:
    return JSONResponse(status_code=503, content=_error_body(exc))


@app.exception_handler(GitHubValidationError)
async def github_validation_handler(
    _: Request, exc: GitHubValidationError
) -> JSONResponse:
    return JSONResponse(status_code=422, content=_error_body(exc))


@app.exception_handler(GitHubAPIError)
async def github_api_handler(_: Request, exc: GitHubAPIError) -> JSONResponse:
    # Upstream GitHub failure (typically 5xx) mapped to Bad Gateway for the client.
    return JSONResponse(status_code=502, content=_error_body(exc))


@app.exception_handler(CredentialEncryptionError)
async def credential_encryption_handler(
    _: Request, exc: CredentialEncryptionError
) -> JSONResponse:
    return JSONResponse(status_code=500, content=_error_body(exc))


@app.exception_handler(CredentialStoreError)
async def credential_store_handler(_: Request, exc: CredentialStoreError) -> JSONResponse:
    return JSONResponse(status_code=500, content=_error_body(exc))


@app.exception_handler(NotFoundError)
async def not_found_handler(_: Request, exc: NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content=_error_body(exc))


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(status_code=400, content=_error_body(exc))


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "service": settings.app_name,
        "module": "module-1-phases-1-5",
        "docs": "/docs",
        "health": f"{settings.api_prefix}/health",
    }
