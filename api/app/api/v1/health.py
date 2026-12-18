"""Health and readiness endpoints."""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.dependencies import settings_dependency
from app.llm.errors import LLMConfigurationError
from app.llm.factory import (
    build_llm_service,
    build_nvidia_llm_service,
    normalize_llm_provider,
)

router = APIRouter(tags=["health"])

_HEALTHY = {"ok", "not_configured"}


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "module": "module-1-repository-engineering-data"}


@router.get("/health/llm")
async def llm_health(
    settings: Settings = Depends(settings_dependency),
) -> JSONResponse:
    """Probe the LLM selected by ``LLM_PROVIDER``. Never includes API keys."""
    try:
        provider_id = normalize_llm_provider(settings.llm_provider)
        report = await build_llm_service(settings).check_connection()
    except LLMConfigurationError as exc:
        body = {
            "status": "request_error",
            "configured": False,
            "reachable": False,
            "provider": "unconfigured",
            "llm_provider": (settings.llm_provider or "").strip() or None,
            "model": None,
            "latency_ms": None,
            "detail": exc.message,
        }
        return JSONResponse(status_code=503, content=body)

    body = report.as_dict()
    body["llm_provider"] = provider_id
    status_code = 200 if report.status in _HEALTHY else 503
    return JSONResponse(status_code=status_code, content=body)


@router.get("/health/nemotron")
async def nemotron_health(
    settings: Settings = Depends(settings_dependency),
) -> JSONResponse:
    """Probe the NVIDIA Nemotron configuration only.

    Kept for backward compatibility. Does not use ``LLM_PROVIDER=gemini`` and
    never reports Gemini connectivity as Nemotron.
    """
    report = await build_nvidia_llm_service(settings).check_connection()
    body = report.as_dict()
    body["llm_provider"] = "nvidia"
    status_code = 200 if report.status in _HEALTHY else 503
    return JSONResponse(status_code=status_code, content=body)
