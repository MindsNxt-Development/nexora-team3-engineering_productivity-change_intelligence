"""Health and readiness endpoints."""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.dependencies import settings_dependency
from app.llm.factory import build_llm_service

router = APIRouter(tags=["health"])

_HEALTHY = {"ok", "not_configured"}


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "module": "module-1-repository-engineering-data"}


@router.get("/health/nemotron")
async def nemotron_health(
    settings: Settings = Depends(settings_dependency),
) -> JSONResponse:
    """Probe the configured Nemotron endpoint. The response never includes the API key."""
    report = await build_llm_service(settings).check_connection()
    body = report.as_dict()
    status_code = 200 if report.status in _HEALTHY else 503
    return JSONResponse(status_code=status_code, content=body)
