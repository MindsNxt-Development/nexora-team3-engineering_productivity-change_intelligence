"""Foundation health endpoint tests."""

from fastapi.testclient import TestClient


def test_health_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["module"] == "module-1-repository-engineering-data"


def test_github_status_without_credentials(client: TestClient) -> None:
    response = client.get("/api/v1/integrations/github/status")
    assert response.status_code == 200
    body = response.json()
    assert body["connected"] is False
    assert body["connection_status"] == "disconnected"
    assert "personal_access_token" not in body
    assert "token" not in body
