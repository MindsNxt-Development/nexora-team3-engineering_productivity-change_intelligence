"""DORA Discovery Phase 5 Stage B — catalogue-wide discovery backend tests."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings
from app.core.exceptions import GitHubPermissionError, GitHubRateLimitError
from app.schemas.repository import CatalogueRepository
from app.schemas.workflow_discovery import (
    CatalogueWorkflowDiscoveryResult,
    RepositoryWorkflowDiscoveryResult,
    WorkflowClassificationResult,
)
from app.schemas.workflow_registry import WorkflowRegistryEntry
from app.services.deployment_workflow_classifier import DeploymentWorkflowClassifier
from app.services.discovery_completeness import (
    derive_discovery_status,
    stale_reconciliation_allowed,
)
from app.services.workflow_registry_service import WorkflowRegistryService
from app.services.workflow_registry_store import WorkflowRegistryStore, new_registry_id


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        credentials_encryption_key=Fernet.generate_key().decode(),
        credentials_file_path=str(tmp_path / "github_connection.enc"),
        workflow_registry_file_path=str(tmp_path / "deployment_workflow_registry.enc"),
        discovery_max_repositories=2,
        discovery_max_yaml_fetches_per_repo=1,
        discovery_max_workflow_pages=1,
        discovery_workflows_per_page=50,
        discovery_repo_concurrency=2,
    )


@pytest.fixture
def store(settings: Settings) -> WorkflowRegistryStore:
    return WorkflowRegistryStore(settings)


def _repo(full_name: str, *, accessible_via: list[str] | None = None) -> CatalogueRepository:
    owner, name = full_name.split("/", 1)
    return CatalogueRepository(
        id=hash(full_name) % 10_000,
        name=name,
        full_name=full_name,
        owner_login=owner,
        description=None,
        html_url=None,
        private=False,
        visibility="public",
        default_branch="main",
        language=None,
        created_at=None,
        updated_at=None,
        pushed_at=None,
        archived=False,
        disabled=False,
        fork=False,
        stargazers_count=None,
        forks_count=None,
        accessible_via=accessible_via or ["conn-a"],
        organisations=[owner],
    )


def _candidate(
    full_name: str,
    path: str,
    *,
    confidence: str = "high",
    environment: str = "production",
    component: str = "frontend",
    branch: str = "main",
    classification: str = "likely_deployment",
) -> WorkflowClassificationResult:
    owner, name = full_name.split("/", 1)
    return WorkflowClassificationResult(
        repository_full_name=full_name,
        owner_login=owner,
        repository_name=name,
        workflow_name=path.rsplit("/", 1)[-1],
        workflow_path=path,
        confidence=confidence,  # type: ignore[arg-type]
        confidence_score=90.0 if confidence == "high" else 55.0,
        classification=classification,  # type: ignore[arg-type]
        suggested_environment=environment,  # type: ignore[arg-type]
        suggested_component=component,  # type: ignore[arg-type]
        expected_branch=branch,
        evidence=["test"],
    )


def _inspected(
    full_name: str,
    workflows: list[WorkflowClassificationResult] | None = None,
    *,
    complete: bool = True,
    truncated: bool = False,
    reason: str = "inspected_ok",
    yaml_fetches: int = 1,
) -> RepositoryWorkflowDiscoveryResult:
    owner, name = full_name.split("/", 1)
    wfs = workflows or []
    return RepositoryWorkflowDiscoveryResult(
        repository_full_name=full_name,
        owner_login=owner,
        repository_name=name,
        workflows=wfs,
        discovery_complete=complete,
        truncated=truncated,
        rate_limited=False,
        workflows_listed=len(wfs),
        yaml_fetches_used=yaml_fetches,
        outcome="inspected",
        outcome_reason=reason,
    )


def test_status_derivation_complete_partial_incomplete_failed() -> None:
    complete_disc = CatalogueWorkflowDiscoveryResult(
        repositories=[_inspected("acme/a"), _inspected("acme/b")],
        selected_repository_count=2,
        processed_repository_count=2,
        discovery_complete=True,
        repositories_inspected=2,
        repositories_skipped=0,
        repositories_failed=0,
    )
    assert (
        derive_discovery_status(
            catalogue_complete=True,
            catalogue_truncated=False,
            discovery=complete_disc,
        )
        == "complete"
    )
    assert stale_reconciliation_allowed("complete") is True

    empty_ok = CatalogueWorkflowDiscoveryResult(
        repositories=[],
        selected_repository_count=0,
        processed_repository_count=0,
        discovery_complete=True,
        repositories_inspected=0,
    )
    assert (
        derive_discovery_status(
            catalogue_complete=True,
            catalogue_truncated=False,
            discovery=empty_ok,
        )
        == "complete"
    )

    capped = CatalogueWorkflowDiscoveryResult(
        repositories=[
            _inspected("acme/a"),
            RepositoryWorkflowDiscoveryResult(
                repository_full_name="acme/b",
                owner_login="acme",
                repository_name="b",
                outcome="skipped",
                outcome_reason="skipped_repository_budget",
                discovery_complete=False,
                truncated=True,
            ),
        ],
        selected_repository_count=2,
        processed_repository_count=1,
        truncated=True,
        discovery_complete=False,
        repositories_inspected=1,
        repositories_skipped=1,
        repository_budget_truncated=True,
    )
    assert (
        derive_discovery_status(
            catalogue_complete=True,
            catalogue_truncated=False,
            discovery=capped,
        )
        == "partial"
    )
    assert stale_reconciliation_allowed("partial") is False

    all_failed = CatalogueWorkflowDiscoveryResult(
        repositories=[
            RepositoryWorkflowDiscoveryResult(
                repository_full_name="acme/a",
                owner_login="acme",
                repository_name="a",
                outcome="failed",
                outcome_reason="failed_permission",
                discovery_complete=False,
                permission_error="denied",
            )
        ],
        selected_repository_count=1,
        processed_repository_count=1,
        discovery_complete=False,
        repositories_inspected=0,
        repositories_failed=1,
    )
    assert (
        derive_discovery_status(
            catalogue_complete=True,
            catalogue_truncated=False,
            discovery=all_failed,
        )
        == "incomplete"
    )

    assert (
        derive_discovery_status(
            catalogue_complete=False,
            catalogue_truncated=True,
            discovery=None,
            hard_failure=True,
        )
        == "failed"
    )
    assert stale_reconciliation_allowed("failed") is False
    assert stale_reconciliation_allowed("incomplete") is False


def _service(
    store: WorkflowRegistryStore,
    *,
    discovery: CatalogueWorkflowDiscoveryResult,
    catalogue_complete: bool = True,
    catalogue_truncated: bool = False,
    catalogue_repos: list[CatalogueRepository] | None = None,
) -> WorkflowRegistryService:
    classifier = MagicMock()
    classifier.discover_catalogue_repositories = AsyncMock(return_value=discovery)
    catalogue = MagicMock()
    catalogue.get_catalogue = AsyncMock(
        return_value=MagicMock(
            repositories=catalogue_repos
            or [_repo(r.repository_full_name) for r in discovery.repositories if r.outcome != "skipped"]
            or [_repo("acme/a")],
            warnings=[],
            discovery_complete=catalogue_complete,
            truncated=catalogue_truncated,
        )
    )
    return WorkflowRegistryService(store, classifier, catalogue)


@pytest.mark.asyncio
async def test_complete_discovery_marks_missing_stale(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _service(
        store,
        discovery=CatalogueWorkflowDiscoveryResult(
            repositories=[
                _inspected(
                    "acme/app",
                    [_candidate("acme/app", ".github/workflows/new.yml")],
                )
            ],
            selected_repository_count=1,
            processed_repository_count=1,
            discovery_complete=True,
            repositories_inspected=1,
            workflows_discovered=1,
            yaml_files_inspected=1,
        ),
        catalogue_repos=[_repo("acme/app")],
    )
    service.ensure_icp_seeds()
    orphan = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/old.yml",
        workflow_filename="old.yml",
        environment="production",
        component="frontend",
        expected_branch="main",
        status="verified",
        source="discovered",
        confidence="high",
        confidence_score=90,
        classification="likely_deployment",
        dora_enabled=True,
        stale=False,
    )
    store.save_entries([*store.load_entries(), orphan])

    result = await service.refresh_from_discovery()
    assert result.discovery_status == "complete"
    assert result.stale_reconciliation_performed is True
    stale = next(e for e in result.entries if e.workflow_path.endswith("old.yml"))
    assert stale.stale is True
    assert stale.dora_enabled is False


@pytest.mark.asyncio
async def test_partial_discovery_does_not_stale_or_disable_dora(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    verified = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/prod.yml",
        workflow_filename="prod.yml",
        environment="production",
        component="backend",
        expected_branch="main",
        status="verified",
        source="discovered",
        confidence="high",
        confidence_score=92,
        classification="likely_deployment",
        dora_enabled=True,
        stale=False,
    )
    store.save_entries([verified])
    # Seed ICP after so ensure during refresh keeps both.
    service = _service(
        store,
        discovery=CatalogueWorkflowDiscoveryResult(
            repositories=[
                _inspected("acme/app", [_candidate("acme/app", ".github/workflows/other.yml")]),
                RepositoryWorkflowDiscoveryResult(
                    repository_full_name="acme/other",
                    owner_login="acme",
                    repository_name="other",
                    outcome="skipped",
                    outcome_reason="skipped_repository_budget",
                    discovery_complete=False,
                    truncated=True,
                ),
            ],
            selected_repository_count=2,
            processed_repository_count=1,
            truncated=True,
            discovery_complete=False,
            repositories_inspected=1,
            repositories_skipped=1,
            repository_budget_truncated=True,
            skip_reasons=["Repository discovery capped"],
        ),
        catalogue_repos=[_repo("acme/app"), _repo("acme/other")],
    )
    result = await service.refresh_from_discovery()
    assert result.discovery_status == "partial"
    assert result.stale_reconciliation_performed is False
    assert result.repositories_skipped == 1
    kept = next(e for e in store.load_entries() if e.workflow_path.endswith("prod.yml"))
    assert kept.stale is False
    assert kept.dora_enabled is True
    assert any("Stale reconciliation skipped" in w for w in result.warnings)


@pytest.mark.asyncio
async def test_catalogue_truncation_not_complete(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _service(
        store,
        discovery=CatalogueWorkflowDiscoveryResult(
            repositories=[_inspected("acme/a")],
            selected_repository_count=1,
            processed_repository_count=1,
            discovery_complete=True,
            repositories_inspected=1,
        ),
        catalogue_complete=False,
        catalogue_truncated=True,
        catalogue_repos=[_repo("acme/a")],
    )
    result = await service.refresh_from_discovery()
    assert result.discovery_status == "partial"
    assert result.discovery_complete is False
    assert result.stale_reconciliation_performed is False


@pytest.mark.asyncio
async def test_failed_repo_not_treated_as_empty(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    verified = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/prod.yml",
        workflow_filename="prod.yml",
        environment="production",
        component="frontend",
        expected_branch="main",
        status="verified",
        source="discovered",
        dora_enabled=True,
        stale=False,
    )
    store.save_entries([verified])
    service = _service(
        store,
        discovery=CatalogueWorkflowDiscoveryResult(
            repositories=[
                RepositoryWorkflowDiscoveryResult(
                    repository_full_name="acme/app",
                    owner_login="acme",
                    repository_name="app",
                    workflows=[],
                    discovery_complete=False,
                    permission_error="Actions denied",
                    outcome="failed",
                    outcome_reason="failed_permission",
                )
            ],
            selected_repository_count=1,
            processed_repository_count=1,
            discovery_complete=False,
            repositories_inspected=0,
            repositories_failed=1,
            failure_reasons=["acme/app: failed_permission"],
        ),
        catalogue_repos=[_repo("acme/app")],
    )
    result = await service.refresh_from_discovery()
    assert result.discovery_status == "incomplete"
    assert result.repositories_failed == 1
    assert result.stale_reconciliation_performed is False
    kept = next(e for e in store.load_entries() if e.workflow_path.endswith("prod.yml"))
    assert kept.stale is False
    assert kept.dora_enabled is True


@pytest.mark.asyncio
async def test_preserves_rejected_edited_and_icp(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = WorkflowRegistryService(
        store,
        MagicMock(
            discover_catalogue_repositories=AsyncMock(
                return_value=CatalogueWorkflowDiscoveryResult(
                    repositories=[
                        _inspected(
                            "acme/app",
                            [
                                _candidate(
                                    "acme/app",
                                    ".github/workflows/edited.yml",
                                    environment="staging",
                                    component="backend",
                                    branch="develop",
                                ),
                                _candidate(
                                    "acme/app",
                                    ".github/workflows/rejected.yml",
                                    confidence="high",
                                ),
                            ],
                        )
                    ],
                    selected_repository_count=1,
                    processed_repository_count=1,
                    discovery_complete=True,
                    repositories_inspected=1,
                    workflows_discovered=2,
                )
            )
        ),
        MagicMock(
            get_catalogue=AsyncMock(
                return_value=MagicMock(
                    repositories=[_repo("acme/app")],
                    warnings=[],
                    discovery_complete=True,
                    truncated=False,
                )
            )
        ),
    )
    seeds = service.ensure_icp_seeds()
    assert len(seeds) == 4
    edited = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/edited.yml",
        workflow_filename="edited.yml",
        environment="production",
        component="frontend",
        expected_branch="main",
        status="pending",
        source="discovered",
        confidence="medium",
        confidence_score=50,
        classification="possible_deployment",
        notes="operator note",
        dora_enabled=False,
    )
    rejected = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/rejected.yml",
        workflow_filename="rejected.yml",
        environment="production",
        component="frontend",
        expected_branch="main",
        status="rejected",
        source="discovered",
        confidence="high",
        confidence_score=90,
        classification="likely_deployment",
        rejection_reasons=["nope"],
        dora_enabled=False,
    )
    store.save_entries([*store.load_entries(), edited, rejected])

    result = await service.refresh_from_discovery()
    assert result.discovery_status == "complete"
    assert result.icp_seed_count == 4
    updated_edited = next(e for e in result.entries if e.workflow_path.endswith("edited.yml"))
    assert updated_edited.environment == "production"
    assert updated_edited.component == "frontend"
    assert updated_edited.expected_branch == "main"
    assert updated_edited.notes == "operator note"
    updated_rejected = next(
        e for e in result.entries if e.workflow_path.endswith("rejected.yml")
    )
    assert updated_rejected.status == "rejected"
    assert updated_rejected.dora_enabled is False


@pytest.mark.asyncio
async def test_repeated_refresh_idempotent(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    discovery = CatalogueWorkflowDiscoveryResult(
        repositories=[
            _inspected(
                "acme/app",
                [_candidate("acme/app", ".github/workflows/deploy.yml")],
            )
        ],
        selected_repository_count=1,
        processed_repository_count=1,
        discovery_complete=True,
        repositories_inspected=1,
        workflows_discovered=1,
        yaml_files_inspected=1,
    )
    service = _service(store, discovery=discovery, catalogue_repos=[_repo("acme/app")])
    first = await service.refresh_from_discovery()
    second = await service.refresh_from_discovery()
    assert first.discovery_status == "complete"
    assert second.discovery_status == "complete"
    paths = sorted(
        e.workflow_path
        for e in second.entries
        if e.repository_full_name == "acme/app"
    )
    assert paths == [".github/workflows/deploy.yml"]
    assert sum(1 for e in second.entries if e.workflow_path.endswith("deploy.yml")) == 1


@pytest.mark.asyncio
async def test_classifier_budget_skip_and_outcomes(settings: Settings) -> None:
    integration = MagicMock()
    client = AsyncMock()
    client.list_workflows = AsyncMock(return_value=([], False, 0))
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)

    classifier = DeploymentWorkflowClassifier(settings, integration)
    repos = [_repo(f"acme/r{i}") for i in range(4)]
    result = await classifier.discover_catalogue_repositories(repos)
    assert result.repository_budget_truncated is True
    assert result.repositories_skipped == 2
    assert result.repositories_inspected == 2
    assert all(
        item.outcome == "skipped"
        for item in result.repositories
        if item.outcome_reason == "skipped_repository_budget"
    )
    assert result.discovery_complete is False


@pytest.mark.asyncio
async def test_yaml_budget_marks_inspected_incomplete(settings: Settings) -> None:
    integration = MagicMock()
    client = AsyncMock()
    workflows = [
        {
            "id": i,
            "name": f"Deploy {i}",
            "path": f".github/workflows/deploy-{i}.yml",
            "state": "active",
        }
        for i in range(3)
    ]
    client.list_workflows = AsyncMock(return_value=(workflows, False, 3))

    async def _file(owner, repo, path, ref=None):
        return MagicMock(decoded_text="name: x\non: push\njobs: {}\n")

    client.get_repository_file_content = AsyncMock(side_effect=_file)
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)

    classifier = DeploymentWorkflowClassifier(settings, integration)
    result = await classifier.discover_catalogue_repositories([_repo("acme/app")])
    assert result.repositories_inspected == 1
    repo = result.repositories[0]
    assert repo.outcome == "inspected"
    assert repo.outcome_reason == "inspected_yaml_budget_exhausted"
    assert repo.discovery_complete is False
    assert repo.yaml_fetches_used == 1


@pytest.mark.asyncio
async def test_permission_failure_outcome(settings: Settings) -> None:
    integration = MagicMock()
    client = AsyncMock()
    client.list_workflows = AsyncMock(
        side_effect=GitHubPermissionError("Actions permission denied")
    )
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)

    classifier = DeploymentWorkflowClassifier(settings, integration)
    result = await classifier.discover_catalogue_repositories([_repo("acme/app")])
    assert result.repositories_failed == 1
    assert result.repositories[0].outcome == "failed"
    assert result.repositories[0].outcome_reason == "failed_permission"


@pytest.mark.asyncio
async def test_rate_limit_outcome(settings: Settings) -> None:
    integration = MagicMock()
    client = AsyncMock()
    client.list_workflows = AsyncMock(side_effect=GitHubRateLimitError("rate limited"))
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)

    classifier = DeploymentWorkflowClassifier(settings, integration)
    result = await classifier.discover_catalogue_repositories([_repo("acme/app")])
    assert result.rate_limited is True
    assert result.repositories_failed == 1
    assert result.repositories[0].outcome_reason == "failed_rate_limit"


@pytest.mark.asyncio
async def test_yaml_cache_avoids_duplicate_fetches(settings: Settings) -> None:
    integration = MagicMock()
    client = AsyncMock()
    client.list_workflows = AsyncMock(
        return_value=(
            [
                {
                    "id": 1,
                    "name": "Deploy",
                    "path": ".github/workflows/deploy.yml",
                    "state": "active",
                }
            ],
            False,
            1,
        )
    )
    client.get_repository_file_content = AsyncMock(
        return_value=MagicMock(
            decoded_text="name: Deploy\non:\n  push:\n    branches: [main]\n"
            "jobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps: []\n"
        )
    )
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)

    classifier = DeploymentWorkflowClassifier(settings, integration)
    # Two catalogue entries same repo shouldn't happen after dedupe, but cache is
    # per refresh — discover same path twice via two discover_repository calls.
    yaml_cache: dict = {}
    await classifier.discover_repository(
        client, "acme", "app", default_branch="main", yaml_cache=yaml_cache
    )
    await classifier.discover_repository(
        client, "acme", "app", default_branch="main", yaml_cache=yaml_cache
    )
    assert client.get_repository_file_content.await_count == 1


@pytest.mark.asyncio
async def test_manual_edit_preserved_across_partial_refresh(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    service = _service(
        store,
        discovery=CatalogueWorkflowDiscoveryResult(
            repositories=[
                _inspected(
                    "acme/app",
                    [
                        _candidate(
                            "acme/app",
                            ".github/workflows/ship.yml",
                            environment="development",
                            branch="dev",
                        )
                    ],
                )
            ],
            selected_repository_count=1,
            processed_repository_count=1,
            discovery_complete=False,
            truncated=True,
            repositories_inspected=1,
            repository_budget_truncated=True,
            repositories_skipped=1,
        ),
        catalogue_repos=[_repo("acme/app")],
    )
    service.ensure_icp_seeds()
    entry = WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name="acme/app",
        owner_login="acme",
        repository_name="app",
        workflow_path=".github/workflows/ship.yml",
        workflow_filename="ship.yml",
        environment="production",
        component="backend",
        expected_branch="main",
        status="verified",
        source="discovered",
        confidence="medium",
        confidence_score=55,
        classification="possible_deployment",
        dora_enabled=True,
    )
    store.save_entries([*store.load_entries(), entry])
    result = await service.refresh_from_discovery()
    assert result.discovery_status == "partial"
    kept = next(e for e in store.load_entries() if e.workflow_path.endswith("ship.yml"))
    assert kept.environment == "production"
    assert kept.component == "backend"
    assert kept.expected_branch == "main"
    assert kept.dora_enabled is True
    assert kept.stale is False


def _verified_entry(
    full_name: str,
    path: str,
    *,
    owner_login: str | None = None,
) -> WorkflowRegistryEntry:
    owner, name = full_name.split("/", 1)
    return WorkflowRegistryEntry(
        id=new_registry_id(),
        repository_full_name=full_name,
        owner_login=owner_login or owner,
        repository_name=name,
        workflow_path=path,
        workflow_filename=path.rsplit("/", 1)[-1],
        environment="production",
        component="frontend",
        expected_branch="main",
        status="verified",
        source="discovered",
        confidence="high",
        confidence_score=90,
        classification="likely_deployment",
        dora_enabled=True,
        stale=False,
    )


@pytest.mark.asyncio
async def test_org_scoped_stale_preserves_other_organisations(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    """Complete org-scoped refresh must not stale-reconcile other organisations."""
    acme_orphan = _verified_entry("acme/app", ".github/workflows/old.yml")
    beta_verified = _verified_entry("beta/app", ".github/workflows/prod.yml")
    store.save_entries([acme_orphan, beta_verified])
    service = _service(
        store,
        discovery=CatalogueWorkflowDiscoveryResult(
            repositories=[
                _inspected(
                    "acme/app",
                    [_candidate("acme/app", ".github/workflows/new.yml")],
                )
            ],
            selected_repository_count=1,
            processed_repository_count=1,
            discovery_complete=True,
            repositories_inspected=1,
            workflows_discovered=1,
            yaml_files_inspected=1,
        ),
        catalogue_repos=[_repo("acme/app"), _repo("beta/app")],
    )
    result = await service.refresh_from_discovery(organisation="acme")
    assert result.discovery_status == "complete"
    assert result.stale_reconciliation_performed is True
    entries = {e.repository_full_name: e for e in store.load_entries() if e.source != "icp_seed"}
    stale_acme = next(
        e for e in store.load_entries() if e.workflow_path.endswith("old.yml")
    )
    kept_beta = next(
        e for e in store.load_entries() if e.repository_full_name == "beta/app"
    )
    assert stale_acme.stale is True
    assert stale_acme.dora_enabled is False
    assert kept_beta.stale is False
    assert kept_beta.dora_enabled is True
    assert "beta/app" in entries


@pytest.mark.asyncio
async def test_repo_scoped_stale_preserves_other_repositories(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    """Complete repo-scoped refresh must not stale-reconcile other repositories."""
    target_orphan = _verified_entry("acme/app", ".github/workflows/old.yml")
    other_verified = _verified_entry("acme/other", ".github/workflows/prod.yml")
    store.save_entries([target_orphan, other_verified])
    service = _service(
        store,
        discovery=CatalogueWorkflowDiscoveryResult(
            repositories=[
                _inspected(
                    "acme/app",
                    [_candidate("acme/app", ".github/workflows/new.yml")],
                )
            ],
            selected_repository_count=1,
            processed_repository_count=1,
            discovery_complete=True,
            repositories_inspected=1,
            workflows_discovered=1,
            yaml_files_inspected=1,
        ),
        catalogue_repos=[_repo("acme/app"), _repo("acme/other")],
    )
    result = await service.refresh_from_discovery(
        organisation="acme", repository="acme/app"
    )
    assert result.discovery_status == "complete"
    assert result.stale_reconciliation_performed is True
    stale_target = next(
        e for e in store.load_entries() if e.workflow_path.endswith("old.yml")
    )
    kept_other = next(
        e for e in store.load_entries() if e.repository_full_name == "acme/other"
    )
    assert stale_target.stale is True
    assert stale_target.dora_enabled is False
    assert kept_other.stale is False
    assert kept_other.dora_enabled is True


@pytest.mark.asyncio
async def test_org_membership_match_stale_uses_inspected_scope(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    """Repos matched via organisations[] (not owner_login) stay in stale scope when inspected."""
    membership_repo = CatalogueRepository(
        id=42,
        name="shared-app",
        full_name="partner/shared-app",
        owner_login="partner",
        description=None,
        html_url=None,
        private=False,
        visibility="public",
        default_branch="main",
        language=None,
        created_at=None,
        updated_at=None,
        pushed_at=None,
        archived=False,
        disabled=False,
        fork=False,
        stargazers_count=None,
        forks_count=None,
        accessible_via=["conn-a"],
        organisations=["acme", "partner"],
    )
    orphan = _verified_entry(
        "partner/shared-app",
        ".github/workflows/old.yml",
        owner_login="partner",
    )
    store.save_entries([orphan])

    # Classifier selects membership matches; registry refresh must use the same inspected set.
    integration = MagicMock()
    client = AsyncMock()
    client.list_workflows = AsyncMock(
        return_value=(
            [
                {
                    "id": 1,
                    "name": "Deploy",
                    "path": ".github/workflows/new.yml",
                    "state": "active",
                }
            ],
            False,
            1,
        )
    )
    client.get_repository_file_content = AsyncMock(
        return_value=MagicMock(
            decoded_text=(
                "name: Deploy\non:\n  push:\n    branches: [main]\n"
                "jobs:\n  deploy:\n    environment: production\n"
                "    runs-on: ubuntu-latest\n    steps: []\n"
            )
        )
    )
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)
    classifier = DeploymentWorkflowClassifier(settings, integration)
    discovery = await classifier.discover_catalogue_repositories(
        [membership_repo, _repo("beta/other")],
        organisation="acme",
    )
    assert discovery.repositories_inspected == 1
    assert discovery.repositories[0].repository_full_name == "partner/shared-app"

    service = _service(
        store,
        discovery=discovery,
        catalogue_repos=[membership_repo, _repo("beta/other")],
    )
    result = await service.refresh_from_discovery(organisation="acme")
    assert result.discovery_status == "complete"
    assert result.stale_reconciliation_performed is True
    stale = next(e for e in store.load_entries() if e.workflow_path.endswith("old.yml"))
    assert stale.stale is True
    assert stale.dora_enabled is False


@pytest.mark.asyncio
async def test_classifier_org_filter_matches_organisations_membership(
    settings: Settings,
) -> None:
    integration = MagicMock()
    client = AsyncMock()
    client.list_workflows = AsyncMock(return_value=([], False, 0))
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)
    classifier = DeploymentWorkflowClassifier(settings, integration)

    membership = CatalogueRepository(
        id=7,
        name="shared",
        full_name="partner/shared",
        owner_login="partner",
        description=None,
        html_url=None,
        private=False,
        visibility="public",
        default_branch="main",
        language=None,
        created_at=None,
        updated_at=None,
        pushed_at=None,
        archived=False,
        disabled=False,
        fork=False,
        stargazers_count=None,
        forks_count=None,
        accessible_via=["conn-a"],
        organisations=["acme"],
    )
    result = await classifier.discover_catalogue_repositories(
        [membership, _repo("beta/x")],
        organisation="acme",
    )
    names = {item.repository_full_name for item in result.repositories}
    assert names == {"partner/shared"}


@pytest.mark.asyncio
async def test_yaml_budget_exhaustion_reports_partial_and_skips_stale(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    """YAML budget exhaustion is incomplete coverage → partial; never disable verified DORA."""
    verified = _verified_entry("acme/app", ".github/workflows/prod.yml")
    store.save_entries([verified])

    integration = MagicMock()
    client = AsyncMock()
    workflows = [
        {
            "id": i,
            "name": f"Deploy {i}",
            "path": f".github/workflows/deploy-{i}.yml",
            "state": "active",
        }
        for i in range(3)
    ]
    client.list_workflows = AsyncMock(return_value=(workflows, False, 3))
    client.get_repository_file_content = AsyncMock(
        return_value=MagicMock(decoded_text="name: x\non: push\njobs: {}\n")
    )
    client.aclose = AsyncMock()
    integration.build_client_for = MagicMock(return_value=client)
    classifier = DeploymentWorkflowClassifier(settings, integration)
    discovery = await classifier.discover_catalogue_repositories([_repo("acme/app")])
    assert discovery.repositories[0].outcome_reason == "inspected_yaml_budget_exhausted"
    assert discovery.repositories[0].discovery_complete is False

    service = _service(store, discovery=discovery, catalogue_repos=[_repo("acme/app")])
    result = await service.refresh_from_discovery()
    assert result.discovery_status == "partial"
    assert result.stale_reconciliation_performed is False
    kept = next(e for e in store.load_entries() if e.workflow_path.endswith("prod.yml"))
    assert kept.stale is False
    assert kept.dora_enabled is True


@pytest.mark.asyncio
async def test_repository_budget_exhaustion_reports_partial_coverage(
    settings: Settings, store: WorkflowRegistryStore
) -> None:
    discovery = CatalogueWorkflowDiscoveryResult(
        repositories=[
            _inspected("acme/r0", [_candidate("acme/r0", ".github/workflows/a.yml")]),
            _inspected("acme/r1", [_candidate("acme/r1", ".github/workflows/b.yml")]),
            RepositoryWorkflowDiscoveryResult(
                repository_full_name="acme/r2",
                owner_login="acme",
                repository_name="r2",
                outcome="skipped",
                outcome_reason="skipped_repository_budget",
                discovery_complete=False,
                truncated=True,
            ),
        ],
        selected_repository_count=3,
        processed_repository_count=2,
        truncated=True,
        discovery_complete=False,
        repositories_inspected=2,
        repositories_skipped=1,
        repository_budget_truncated=True,
        skip_reasons=["Repository discovery capped"],
    )
    service = _service(
        store,
        discovery=discovery,
        catalogue_repos=[_repo("acme/r0"), _repo("acme/r1"), _repo("acme/r2")],
    )
    result = await service.refresh_from_discovery()
    assert result.discovery_status == "partial"
    assert result.repositories_skipped == 1
    assert result.stale_reconciliation_performed is False
    assert any("Stale reconciliation skipped" in w for w in result.warnings)
