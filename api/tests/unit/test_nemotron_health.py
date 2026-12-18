"""Nemotron connectivity endpoint. The live provider is not called."""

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


def test_nemotron_health_reports_missing_configuration(client: TestClient) -> None:
    response = client.get("/api/v1/health/nemotron")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "not_configured"
    assert body["configured"] is False
    assert body["reachable"] is False
    assert body["provider"] == "openai-compatible"
    assert body["llm_provider"] == "nvidia"
    assert body["model"] == "nvidia/nemotron-3-ultra-550b-a55b"
    assert "api_key" not in body
    assert "authorization" not in body
    assert "NVIDIA_API_KEY" not in json.dumps(body)


def test_nemotron_health_reports_a_mocked_connection(
    client: TestClient, settings: Settings, monkeypatch
) -> None:
    report = LLMConnectionReport(
        status="ok",
        configured=True,
        reachable=True,
        provider="openai-compatible",
        model=settings.nvidia_model,
        latency_ms=12,
        detail=None,
    )

    def build(_settings: Settings) -> LLMService:
        return _ReportingService(report)  # type: ignore[return-value]

    monkeypatch.setattr("app.api.v1.health.build_nvidia_llm_service", build)
    response = client.get("/api/v1/health/nemotron")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["reachable"] is True
    assert body["latency_ms"] == 12
    assert body["llm_provider"] == "nvidia"
    assert "api_key" not in body


def test_nemotron_health_hides_credentials_when_the_probe_fails(
    client: TestClient, monkeypatch
) -> None:
    secret = "sk-live-secret"
    report = LLMConnectionReport(
        status="auth_error",
        configured=True,
        reachable=False,
        provider="openai-compatible",
        model="nvidia/nemotron-3-ultra-550b-a55b",
        latency_ms=4,
        detail="rejected credential [REDACTED]",
    )

    def build(_settings: Settings) -> LLMService:
        return _ReportingService(report)  # type: ignore[return-value]

    monkeypatch.setattr("app.api.v1.health.build_nvidia_llm_service", build)
    response = client.get("/api/v1/health/nemotron")
    assert response.status_code == 503
    encoded = json.dumps(response.json())
    assert secret not in encoded
    assert response.json()["status"] == "auth_error"
    assert response.json()["llm_provider"] == "nvidia"


def test_existing_health_endpoint_is_unchanged(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "module": "module-1-repository-engineering-data",
    }
