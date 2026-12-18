"""Generic LLM health endpoint and legacy Nemotron health compatibility."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.llm.models import LLMConnectionReport
from app.llm.service import LLMService


class _ReportingService:
    def __init__(self, report: LLMConnectionReport) -> None:
        self._report = report

    async def check_connection(self) -> LLMConnectionReport:
        return self._report


def test_llm_health_reports_selected_nvidia_provider(
    client: TestClient, settings: Settings, monkeypatch
) -> None:
    report = LLMConnectionReport(
        status="ok",
        configured=True,
        reachable=True,
        provider="openai-compatible",
        model=settings.nvidia_model,
        latency_ms=9,
        detail=None,
    )

    def build(_settings: Settings) -> LLMService:
        return _ReportingService(report)  # type: ignore[return-value]

    monkeypatch.setattr("app.api.v1.health.build_llm_service", build)
    monkeypatch.setattr(settings, "llm_provider", "nvidia")
    response = client.get("/api/v1/health/llm")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["llm_provider"] == "nvidia"
    assert body["model"] == settings.nvidia_model
    assert "api_key" not in body
    assert "GEMINI_API_KEY" not in json.dumps(body)
    assert "NVIDIA_API_KEY" not in json.dumps(body)


def test_llm_health_reports_selected_gemini_provider(
    client: TestClient, settings: Settings, monkeypatch
) -> None:
    report = LLMConnectionReport(
        status="ok",
        configured=True,
        reachable=True,
        provider="openai-compatible",
        model="gemini-2.5-flash",
        latency_ms=11,
        detail=None,
    )

    def build(_settings: Settings) -> LLMService:
        return _ReportingService(report)  # type: ignore[return-value]

    monkeypatch.setattr("app.api.v1.health.build_llm_service", build)
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    response = client.get("/api/v1/health/llm")
    assert response.status_code == 200
    body = response.json()
    assert body["llm_provider"] == "gemini"
    assert body["model"] == "gemini-2.5-flash"
    assert body["status"] == "ok"


def test_llm_health_invalid_provider_is_configuration_error(
    client: TestClient, settings: Settings, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    response = client.get("/api/v1/health/llm")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "request_error"
    assert body["configured"] is False
    assert body["llm_provider"] == "anthropic"
    assert "Unsupported LLM_PROVIDER" in (body.get("detail") or "")


def test_llm_health_hides_credentials_on_failure(
    client: TestClient, settings: Settings, monkeypatch
) -> None:
    secret = "sk-live-secret"
    report = LLMConnectionReport(
        status="auth_error",
        configured=True,
        reachable=False,
        provider="openai-compatible",
        model="gemini-2.5-flash",
        latency_ms=3,
        detail="rejected credential [REDACTED]",
    )

    def build(_settings: Settings) -> LLMService:
        return _ReportingService(report)  # type: ignore[return-value]

    monkeypatch.setattr("app.api.v1.health.build_llm_service", build)
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    response = client.get("/api/v1/health/llm")
    assert response.status_code == 503
    encoded = json.dumps(response.json())
    assert secret not in encoded
    assert response.json()["llm_provider"] == "gemini"


def test_nemotron_health_still_probes_nvidia_when_gemini_selected(
    client: TestClient, settings: Settings, monkeypatch
) -> None:
    """Legacy route must not advertise Gemini as Nemotron."""
    report = LLMConnectionReport(
        status="ok",
        configured=True,
        reachable=True,
        provider="openai-compatible",
        model=settings.nvidia_model,
        latency_ms=5,
        detail=None,
    )
    seen: list[str] = []

    def build_nvidia(_settings: Settings) -> LLMService:
        seen.append("nvidia")
        return _ReportingService(report)  # type: ignore[return-value]

    def build_selected(_settings: Settings) -> LLMService:
        seen.append("selected")
        raise AssertionError("Nemotron health must not use the selected Gemini service.")

    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr("app.api.v1.health.build_nvidia_llm_service", build_nvidia)
    monkeypatch.setattr("app.api.v1.health.build_llm_service", build_selected)
    response = client.get("/api/v1/health/nemotron")
    assert response.status_code == 200
    body = response.json()
    assert body["llm_provider"] == "nvidia"
    assert body["model"] == settings.nvidia_model
    assert seen == ["nvidia"]
