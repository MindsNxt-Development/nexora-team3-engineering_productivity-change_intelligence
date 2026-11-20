"""DORA Discovery Phase 4 — auto-verification and registry→DORA integration."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from app.clients.github_client import GitHubClient
from app.core.config import Settings
from app.core.deployment_workflows import list_all_deployment_workflows
from app.schemas.workflow_discovery import (
    CatalogueWorkflowDiscoveryResult,
    RepositoryWorkflowDiscoveryResult,
    WorkflowClassificationResult,
)
from app.schemas.workflow_registry import WorkflowRegistryEntry
from app.services.deployment_service import DeploymentService
from app.services.dora_workflow_config import (
    can_auto_verify_high_confidence,
    compute_dora_enabled,
    entry_to_deployment_config,
    is_dora_eligible_entry,
    workflows_for_repository,
)
from app.services.workflow_registry_service import WorkflowRegistryService
from app.services.workflow_registry_store import WorkflowRegistryStore, new_registry_id

ORG = "indiacollab"
FE_REPO = "India-collaboration-frontend"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        deployments_max_pages_per_workflow=2,
        deployments_github_per_page=30,
    )


@pytest.fixture
def store(settings: Settings) -> WorkflowRegistryStore:
    return WorkflowRegistryStore(settings)


def _svc(store: WorkflowRegistryStore, discovery=None) -> WorkflowRegistryService:
    classifier = AsyncMock()
    classifier.discover_catalogue_repositories = AsyncMock(
        return_value=discovery
        or CatalogueWorkflowDiscoveryResult(
            repositories=[],
            selected_repository_count=0,
            processed_repository_count=0,
            discovery_complete=True,
        )
    )
    catalogue = AsyncMock()
    catalogue.get_catalogue = AsyncMock(
        return_value=type("C", (), {"repositories": [], "warnings": []})()
    )
    return WorkflowRegistryService(store, classifier, catalogue)


def test_auto_verify_rules_high_production_only() -> None:
    base = WorkflowRegistryEntry(
        id="x",
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/prod.yml",
        workflow_filename="prod.yml",
        environment="production",
        component="frontend",
        expected_branch="main",
        status="pending",
        source="discovered",
        confidence="high",
        confidence_score=90,
        classification="likely_deployment",
    )
    assert can_auto_verify_high_confidence(base) is True

    medium = base.model_copy(update={"confidence": "medium"})
    assert can_auto_verify_high_confidence(medium) is False

    development = base.model_copy(update={"environment": "development"})
    assert can_auto_verify_high_confidence(development) is False

    no_component = base.model_copy(update={"component": None})
    assert can_auto_verify_high_confidence(no_component) is False

    no_branch = base.model_copy(update={"expected_branch": None})
    assert can_auto_verify_high_confidence(no_branch) is False

    ci = base.model_copy(update={"classification": "likely_ci", "confidence": "low"})
    assert can_auto_verify_high_confidence(ci) is False


@pytest.mark.asyncio
async def test_refresh_auto_verifies_high_keeps_medium_pending(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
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
                        workflow_name="Deploy Prod",
                        workflow_path=".github/workflows/deploy-prod.yml",
                        confidence="high",
                        confidence_score=95,
                        classification="likely_deployment",
                        suggested_environment="production",
                        suggested_component="backend",
                        expected_branch="main",
                        evidence=["environment: production"],
                    ),
                    WorkflowClassificationResult(
                        repository_full_name="acme/app",
                        owner_login="acme",
                        repository_name="app",
                        workflow_name="Maybe Deploy",
                        workflow_path=".github/workflows/maybe.yml",
                        confidence="medium",
                        confidence_score=55,
                        classification="possible_deployment",
                        suggested_environment="production",
                        suggested_component="backend",
                        expected_branch="main",
                        evidence=["deploy"],
                    ),
                    WorkflowClassificationResult(
                        repository_full_name="acme/app",
                        owner_login="acme",
                        repository_name="app",
                        workflow_name="CI",
                        workflow_path=".github/workflows/ci.yml",
                        confidence="low",
                        confidence_score=5,
                        classification="likely_ci",
                        suggested_environment="unknown",
                        evidence=["ci"],
                        rejection_reasons=["CI"],
                    ),
                ],
                discovery_complete=True,
            )
        ],
        selected_repository_count=1,
        processed_repository_count=1,
        discovery_complete=True,
    )
    service = _svc(store, discovery=discovery)
    result = await service.refresh_from_discovery()
    by_path = {e.workflow_path: e for e in result.entries if e.owner_login == "acme"}
    assert by_path[".github/workflows/deploy-prod.yml"].status == "verified"
    assert by_path[".github/workflows/deploy-prod.yml"].dora_enabled is True
    assert by_path[".github/workflows/maybe.yml"].status == "pending"
    assert by_path[".github/workflows/maybe.yml"].dora_enabled is False
    assert ".github/workflows/ci.yml" not in by_path


def test_manual_confirm_enables_dora(settings: Settings, store: WorkflowRegistryStore) -> None:
    service = _svc(store)
    service.ensure_icp_seeds()
    pending = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/svc",
        owner_login="acme",
        repository_name="svc",
        workflow_path=".github/workflows/ship.yml",
        workflow_filename="ship.yml",
        environment="development",
        component="frontend",
        expected_branch="develop",
        status="pending",
        source="discovered",
        confidence="medium",
        confidence_score=50,
        classification="possible_deployment",
        dora_enabled=False,
    )
    store.save_entries([*store.load_entries(), pending])
    confirmed = service.confirm_entry(pending.id)
    assert confirmed.status == "verified"
    assert confirmed.dora_enabled is True
    configs = workflows_for_repository(store, "acme", "svc")
    assert len(configs) == 1
    assert configs[0].environment == "development"


def test_rejected_and_stale_excluded_from_dora(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _svc(store)
    service.ensure_icp_seeds()
    rejected = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/svc",
        owner_login="acme",
        repository_name="svc",
        workflow_path=".github/workflows/bad.yml",
        workflow_filename="bad.yml",
        environment="production",
        component="backend",
        expected_branch="main",
        status="rejected",
        source="discovered",
        confidence="high",
        confidence_score=90,
        classification="likely_deployment",
        dora_enabled=False,
    )
    stale = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/svc",
        owner_login="acme",
        repository_name="svc",
        workflow_path=".github/workflows/old.yml",
        workflow_filename="old.yml",
        environment="production",
        component="backend",
        expected_branch="main",
        status="verified",
        source="discovered",
        confidence="high",
        confidence_score=90,
        classification="likely_deployment",
        stale=True,
        dora_enabled=True,
    )
    store.save_entries([*store.load_entries(), rejected, stale])
    assert entry_to_deployment_config(rejected) is None
    assert is_dora_eligible_entry(stale.model_copy(update={"dora_enabled": True})) is False
    # compute_dora_enabled forces false when stale
    assert compute_dora_enabled(stale) is False
    configs = workflows_for_repository(store, "acme", "svc")
    assert configs == ()


def test_icp_seeds_feed_dora_and_multiple_workflows_per_repo(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _svc(store)
    service.ensure_icp_seeds()
    configs = workflows_for_repository(store, ORG, FE_REPO)
    assert len(configs) == 2
    envs = {c.environment for c in configs}
    assert envs == {"production", "development"}
    assert all(c.component == "frontend" for c in configs)
    # Hardcoded ICP list still matches seed paths.
    icp_paths = {
        c.workflow_path
        for c in list_all_deployment_workflows()
        if c.repository_full_name.lower().endswith(FE_REPO.lower())
    }
    assert {c.workflow_path for c in configs} == icp_paths


@pytest.mark.asyncio
async def test_collect_uses_registry_production_filter_and_dedupe(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _svc(store)
    service.ensure_icp_seeds()
    # Add a second verified production workflow on the same ICP frontend repo.
    extra = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name=f"{ORG}/{FE_REPO}",
        owner_login=ORG,
        repository_name=FE_REPO,
        workflow_path=".github/workflows/extra-prod.yml",
        workflow_filename="extra-prod.yml",
        workflow_name="Extra Prod",
        environment="production",
        component="frontend",
        expected_branch="main",
        status="verified",
        source="discovered",
        confidence="high",
        confidence_score=90,
        classification="likely_deployment",
        dora_enabled=True,
    )
    store.save_entries([*store.load_entries(), extra])

    github = AsyncMock(spec=GitHubClient)
    github.get_repository = AsyncMock(return_value={"id": 1, "full_name": f"{ORG}/{FE_REPO}"})

    async def list_runs(owner, repo, workflow_id, **kwargs):
        run_id = 101 if workflow_id == "production-frontend.yml" else 202
        run = {
            "id": run_id,
            "name": "deploy",
            "path": f".github/workflows/{workflow_id}",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "head_branch": "main",
            "head_sha": "a" * 40,
            "html_url": f"https://example.com/{run_id}",
            "run_attempt": 1,
            "run_number": 1,
            "workflow_id": 50,
            "created_at": "2024-06-02T10:00:00Z",
            "updated_at": "2024-06-02T10:05:00Z",
            "run_started_at": "2024-06-02T10:00:00Z",
            "completed_at": "2024-06-02T10:05:00Z",
        }
        return ([run], False)

    github.list_workflow_runs = AsyncMock(side_effect=list_runs)
    deployments = DeploymentService(github, settings, registry_store=store)
    result = await deployments.collect_deployment_events(
        ORG,
        FE_REPO,
        fetch_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        fetch_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
        environment="production",
        verify_repository=True,
    )
    assert result.configured is True
    # Only production workflows collected (dev excluded by filter).
    assert all(e.environment == "production" for e in result.events)
    assert len(result.events) == 2
    assert {e.run_id for e in result.events} == {101, 202}
    # Development workflows exist in registry but were not fetched for production filter.
    filenames_called = [c.args[2] for c in github.list_workflow_runs.await_args_list]
    assert "deploy-frontend.yml" not in filenames_called
    assert "production-frontend.yml" in filenames_called
    assert "extra-prod.yml" in filenames_called


@pytest.mark.asyncio
async def test_unconfigured_repo_remains_unconfigured(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _svc(store)
    service.ensure_icp_seeds()
    github = AsyncMock(spec=GitHubClient)
    deployments = DeploymentService(github, settings, registry_store=store)
    result = await deployments.collect_deployment_events(
        "other",
        "unknown-repo",
        fetch_from=datetime(2024, 6, 1, tzinfo=timezone.utc),
        fetch_to=datetime(2024, 6, 8, tzinfo=timezone.utc),
        environment="production",
        verify_repository=False,
    )
    assert result.configured is False
    assert result.events == []
    github.list_workflow_runs.assert_not_called()
