"""DORA Discovery Phase 3 — workflow registry store and service tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.deployment_workflows import list_all_deployment_workflows
from app.core.exceptions import GitHubValidationError
from app.dependencies import settings_dependency
from app.main import app
from app.schemas.workflow_discovery import (
    CatalogueWorkflowDiscoveryResult,
    RepositoryWorkflowDiscoveryResult,
    WorkflowClassificationResult,
)
from app.schemas.workflow_registry import WorkflowRegistryEntry, WorkflowRegistryUpdateRequest
from app.services.workflow_registry_service import WorkflowRegistryService
from app.services.workflow_registry_store import WorkflowRegistryStore, new_registry_id


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    key = Fernet.generate_key().decode()
    return Settings(
        credentials_encryption_key=key,
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
    )


@pytest.fixture
def store(settings: Settings) -> WorkflowRegistryStore:
    return WorkflowRegistryStore(settings)


def _service(
    settings: Settings,
    store: WorkflowRegistryStore,
    *,
    discovery: CatalogueWorkflowDiscoveryResult | None = None,
) -> WorkflowRegistryService:
    classifier = MagicMock()
    classifier.discover_catalogue_repositories = AsyncMock(
        return_value=discovery
        or CatalogueWorkflowDiscoveryResult(
            repositories=[],
            selected_repository_count=0,
            processed_repository_count=0,
            truncated=False,
            rate_limited=False,
            discovery_complete=True,
            warnings=[],
        )
    )
    catalogue = MagicMock()
    catalogue.get_catalogue = AsyncMock(
        return_value=MagicMock(repositories=[], warnings=[])
    )
    return WorkflowRegistryService(store, classifier, catalogue)


def test_icp_seeds_preserved_as_verified(settings: Settings, store: WorkflowRegistryStore) -> None:
    service = _service(settings, store)
    entries = service.ensure_icp_seeds()
    assert len(entries) == 4
    assert all(item.source == "icp_seed" for item in entries)
    assert all(item.status == "verified" for item in entries)
    assert all(item.dora_enabled is True for item in entries)
    paths = {item.workflow_path for item in entries}
    expected = {cfg.workflow_path for cfg in list_all_deployment_workflows()}
    assert paths == expected

    # Reloading does not duplicate seeds.
    again = service.ensure_icp_seeds()
    assert len(again) == 4
    loaded = store.load_entries()
    assert len(loaded) == 4


def test_confirm_edit_reject_and_persistence(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _service(settings, store)
    service.ensure_icp_seeds()
    # Inject a pending discovered candidate via store.
    pending = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/deploy-prod.yml",
        workflow_filename="deploy-prod.yml",
        workflow_name="Deploy Prod",
        environment="unknown",
        component="frontend",
        expected_branch="main",
        status="pending",
        source="discovered",
        confidence="high",
        confidence_score=88.0,
        classification="likely_deployment",
        evidence=["name suggests deploy"],
        dora_enabled=False,
    )
    entries = store.load_entries()
    store.save_entries([*entries, pending])

    with pytest.raises(GitHubValidationError, match="environment"):
        service.confirm_entry(pending.id)

    updated = service.update_entry(
        pending.id,
        WorkflowRegistryUpdateRequest(environment="production", component="frontend"),
    )
    assert updated.environment == "production"

    confirmed = service.confirm_entry(pending.id)
    assert confirmed.status == "verified"
    assert confirmed.dora_enabled is True

    # Persistence across new service instance.
    service2 = _service(settings, store)
    loaded = service2.get_entry(pending.id)
    assert loaded.status == "verified"
    assert loaded.environment == "production"
    assert loaded.dora_enabled is True

    rejected = service2.reject_entry(pending.id, reason="Not a real deploy")
    assert rejected.status == "rejected"
    assert rejected.dora_enabled is False
    assert "Not a real deploy" in rejected.rejection_reasons[0]


def test_cannot_reject_icp_seed(settings: Settings, store: WorkflowRegistryStore) -> None:
    service = _service(settings, store)
    seeds = service.ensure_icp_seeds()
    with pytest.raises(GitHubValidationError, match="ICP seed"):
        service.reject_entry(seeds[0].id)


@pytest.mark.asyncio
async def test_refresh_ingests_multiple_repos_keeps_high_pending(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    discovery = CatalogueWorkflowDiscoveryResult(
        repositories=[
            RepositoryWorkflowDiscoveryResult(
                repository_full_name="acme/frontend",
                owner_login="acme",
                repository_name="frontend",
                workflows=[
                    WorkflowClassificationResult(
                        repository_full_name="acme/frontend",
                        owner_login="acme",
                        repository_name="frontend",
                        workflow_id=11,
                        workflow_name="Deploy Frontend (Production)",
                        workflow_path=".github/workflows/production-frontend.yml",
                        confidence="high",
                        confidence_score=92.0,
                        classification="likely_deployment",
                        suggested_environment="production",
                        suggested_component="frontend",
                        expected_branch="main",
                        evidence=["environment: production"],
                        dora_enabled=False,
                    ),
                    WorkflowClassificationResult(
                        repository_full_name="acme/frontend",
                        owner_login="acme",
                        repository_name="frontend",
                        workflow_id=12,
                        workflow_name="CI",
                        workflow_path=".github/workflows/ci.yml",
                        confidence="low",
                        confidence_score=5.0,
                        classification="likely_ci",
                        suggested_environment="unknown",
                        evidence=["ci"],
                        rejection_reasons=["CI"],
                        dora_enabled=False,
                    ),
                ],
                discovery_complete=True,
            ),
            RepositoryWorkflowDiscoveryResult(
                repository_full_name="acme/backend",
                owner_login="acme",
                repository_name="backend",
                workflows=[
                    WorkflowClassificationResult(
                        repository_full_name="acme/backend",
                        owner_login="acme",
                        repository_name="backend",
                        workflow_id=21,
                        workflow_name="Deploy Backend",
                        workflow_path=".github/workflows/deploy-backend.yml",
                        confidence="medium",
                        confidence_score=55.0,
                        classification="possible_deployment",
                        suggested_environment="development",
                        suggested_component="backend",
                        expected_branch="develop",
                        evidence=["deploy name"],
                        uncertainty_reasons=["confirm"],
                        dora_enabled=False,
                    )
                ],
                discovery_complete=True,
            ),
        ],
        selected_repository_count=2,
        processed_repository_count=2,
        discovery_complete=True,
    )
    service = _service(settings, store, discovery=discovery)
    result = await service.refresh_from_discovery()
    # HIGH production with component+branch auto-verifies; MEDIUM stays pending.
    pending = [item for item in result.entries if item.status == "pending"]
    assert len(pending) == 1
    assert pending[0].confidence == "medium"
    assert pending[0].dora_enabled is False
    high = next(
        item
        for item in result.entries
        if item.workflow_path.endswith("production-frontend.yml")
        and item.source == "discovered"
    )
    assert high.status == "verified"
    assert high.dora_enabled is True
    assert "Auto-verified" in " ".join(high.uncertainty_reasons)
    assert not any(item.workflow_path.endswith("ci.yml") for item in result.entries)
    assert result.icp_seed_count == 4
    assert result.dora_uses_registry is True


@pytest.mark.asyncio
async def test_stale_workflow_detection(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _service(settings, store)
    service.ensure_icp_seeds()
    orphan = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/old-deploy.yml",
        workflow_filename="old-deploy.yml",
        environment="production",
        status="pending",
        source="discovered",
        confidence="medium",
        confidence_score=50.0,
        classification="possible_deployment",
        stale=False,
        dora_enabled=False,
    )
    store.save_entries([*store.load_entries(), orphan])

    # Discovery for acme/app returns nothing matching orphan path.
    discovery = CatalogueWorkflowDiscoveryResult(
        repositories=[
            RepositoryWorkflowDiscoveryResult(
                repository_full_name="acme/app",
                owner_login="acme",
                repository_name="app",
                workflows=[
                    WorkflowClassificationResult(
                        repository_full_name="acme/app",
                        owner_login="acme",
                        repository_name="app",
                        workflow_name="Deploy New",
                        workflow_path=".github/workflows/deploy-new.yml",
                        confidence="medium",
                        confidence_score=60.0,
                        classification="possible_deployment",
                        suggested_environment="production",
                        evidence=["deploy"],
                        dora_enabled=False,
                    )
                ],
                discovery_complete=True,
            )
        ],
        selected_repository_count=1,
        processed_repository_count=1,
        discovery_complete=True,
    )
    service = _service(settings, store, discovery=discovery)
    result = await service.refresh_from_discovery(organisation="acme", repository="acme/app")
    stale = next(item for item in result.entries if item.workflow_path.endswith("old-deploy.yml"))
    assert stale.stale is True
    fresh = next(item for item in result.entries if item.workflow_path.endswith("deploy-new.yml"))
    assert fresh.stale is False
    assert fresh.status == "pending"


def test_api_list_seeds(settings: Settings) -> None:
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)
    response = client.get("/api/v1/deployment-workflows")
    assert response.status_code == 200
    body = response.json()
    assert body["icp_seed_count"] == 4
    assert body["verified_count"] >= 4
    assert body["dora_uses_registry"] is True
    assert all(
        entry["dora_enabled"] is True
        for entry in body["entries"]
        if entry["source"] == "icp_seed"
    )


def test_api_confirm_edit_reject(settings: Settings) -> None:
    app.dependency_overrides[settings_dependency] = lambda: settings
    client = TestClient(app)
    # Seed via list.
    listed = client.get("/api/v1/deployment-workflows")
    assert listed.status_code == 200

    store = WorkflowRegistryStore(settings)
    pending = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/svc",
        owner_login="acme",
        repository_name="svc",
        workflow_path=".github/workflows/ship.yml",
        workflow_filename="ship.yml",
        workflow_name="Ship",
        environment="unknown",
        status="pending",
        source="discovered",
        confidence="medium",
        confidence_score=60.0,
        classification="possible_deployment",
        dora_enabled=False,
    )
    store.save_entries([*store.load_entries(), pending])

    bad = client.post(f"/api/v1/deployment-workflows/{pending.id}/confirm")
    assert bad.status_code == 422

    patched = client.patch(
        f"/api/v1/deployment-workflows/{pending.id}",
        json={"environment": "production", "component": "backend", "expected_branch": "main"},
    )
    assert patched.status_code == 200
    assert patched.json()["environment"] == "production"

    confirmed = client.post(f"/api/v1/deployment-workflows/{pending.id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "verified"
    assert confirmed.json()["dora_enabled"] is True

    rejected = client.post(
        f"/api/v1/deployment-workflows/{pending.id}/reject",
        params={"reason": "duplicate"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["dora_enabled"] is False
