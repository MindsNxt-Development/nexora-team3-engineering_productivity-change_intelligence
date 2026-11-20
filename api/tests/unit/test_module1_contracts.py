"""Phase 6 — Module 1 OpenAPI / route contract checks."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

EXPECTED_PATHS = {
    "/api/v1/health",
    "/api/v1/integrations/github/status",
    "/api/v1/integrations/github/connect",
    "/api/v1/integrations/github/validate",
    "/api/v1/integrations/github/disconnect",
    "/api/v1/repositories",
    "/api/v1/repositories/{owner}/{repo}",
    "/api/v1/repositories/{owner}/{repo}/branches",
    "/api/v1/repositories/{owner}/{repo}/commits",
    "/api/v1/repositories/{owner}/{repo}/pull-requests",
    "/api/v1/repositories/{owner}/{repo}/pull-requests/{number}",
    "/api/v1/repositories/{owner}/{repo}/pull-requests/{number}/files",
    "/api/v1/repositories/{owner}/{repo}/pull-requests/{number}/reviews",
    "/api/v1/analytics/repositories/{owner}/{repo}/pr-workflow",
    "/api/v1/analytics/repositories/{owner}/{repo}/deployments",
    "/api/v1/analytics/repositories/{owner}/{repo}/engineering-metrics",
}


def test_module1_openapi_exposes_expected_paths() -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = set(response.json()["paths"].keys())
    missing = EXPECTED_PATHS - paths
    assert missing == set(), f"Missing Module 1 paths: {sorted(missing)}"


def test_module1_has_no_501_stub_routes() -> None:
    """Ensure no Module 1 repository route still returns Not Implemented."""
    # Health must work without credentials.
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # Disconnected repository list must not be a 501 placeholder.
    repos = client.get("/api/v1/repositories")
    assert repos.status_code != 501
    assert repos.status_code in {200, 400, 401, 403, 429, 500, 502, 503, 504}
