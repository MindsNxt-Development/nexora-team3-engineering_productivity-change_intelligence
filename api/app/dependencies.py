"""FastAPI dependency providers for Module 1 and Module 2."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends

from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings
from app.db.session import get_db  # noqa: F401 — FastAPI Depends(get_db)
from app.services.analytics_service import AnalyticsService
from app.services.credential_store import CredentialStore
from app.services.deployment_service import DeploymentService
from app.services.deployment_workflow_classifier import DeploymentWorkflowClassifier
from app.services.engineering_metrics_service import EngineeringMetricsService
from app.services.github_integration_service import GitHubIntegrationService
from app.services.organisation_metrics_service import OrganisationMetricsService
from app.services.repository_service import RepositoryService
from app.services.unified_catalogue_service import UnifiedCatalogueService
from app.services.unified_engineering_metrics_service import (
    UnifiedEngineeringMetricsService,
)
from app.services.unified_pr_analytics_service import UnifiedPrAnalyticsService
from app.services.workflow_registry_service import WorkflowRegistryService
from app.services.workflow_registry_store import (
    WorkflowRegistryStoreProtocol,
    create_workflow_registry_store,
)
from app.services.analytics_sqlite_provider import AnalyticsSqliteDataProvider
from app.services.lead_time_commit_sync_service import LeadTimeCommitSyncService
from app.services.pr_graph_sync_service import PullRequestGraphSyncService
from app.services.workflow_run_sync_service import WorkflowRunSyncService


def settings_dependency() -> Settings:
    return get_settings()


def credential_store(
    settings: Settings = Depends(settings_dependency),
) -> CredentialStore:
    return CredentialStore(settings)


def github_integration_service(
    settings: Settings = Depends(settings_dependency),
) -> GitHubIntegrationService:
    # Store is created lazily inside the service so /status can respond when the
    # encryption key is missing and no credentials file exists.
    return GitHubIntegrationService(settings)


async def github_client(
    service: GitHubIntegrationService = Depends(github_integration_service),
) -> AsyncIterator[GitHubClient]:
    """Request-scoped GitHub client with HTTP connection reuse and cleanup.

    Each request builds a client bound to the primary stored PAT for Module 1
    compatibility. Clients are never shared across tokens. The underlying httpx
    session is closed when the request finishes.
    """
    client = service.build_client()
    try:
        yield client
    finally:
        await client.aclose()


def repository_service(
    client: GitHubClient = Depends(github_client),
) -> RepositoryService:
    return RepositoryService(client)


def unified_catalogue_service(
    settings: Settings = Depends(settings_dependency),
    integration: GitHubIntegrationService = Depends(github_integration_service),
) -> UnifiedCatalogueService:
    return UnifiedCatalogueService(settings, integration)


def unified_pr_analytics_service(
    settings: Settings = Depends(settings_dependency),
    integration: GitHubIntegrationService = Depends(github_integration_service),
    catalogue: UnifiedCatalogueService = Depends(unified_catalogue_service),
) -> UnifiedPrAnalyticsService:
    return UnifiedPrAnalyticsService(settings, integration, catalogue)


def analytics_service(
    client: GitHubClient = Depends(github_client),
    settings: Settings = Depends(settings_dependency),
) -> AnalyticsService:
    return AnalyticsService(client, settings)


def deployment_workflow_classifier(
    settings: Settings = Depends(settings_dependency),
    integration: GitHubIntegrationService = Depends(github_integration_service),
) -> DeploymentWorkflowClassifier:
    """DORA Discovery Phase 2 — read-only classifier (no DORA enablement)."""
    return DeploymentWorkflowClassifier(settings, integration)


def workflow_registry_store(
    settings: Settings = Depends(settings_dependency),
) -> WorkflowRegistryStoreProtocol:
    return create_workflow_registry_store(settings)


def workflow_run_sync_service(
    settings: Settings = Depends(settings_dependency),
    integration: GitHubIntegrationService = Depends(github_integration_service),
    registry_store: WorkflowRegistryStoreProtocol = Depends(workflow_registry_store),
) -> WorkflowRunSyncService:
    """Phase 4 — manual workflow-run synchronisation into SQLite."""
    return WorkflowRunSyncService(settings, integration, registry_store)


def pr_graph_sync_service(
    settings: Settings = Depends(settings_dependency),
    integration: GitHubIntegrationService = Depends(github_integration_service),
) -> PullRequestGraphSyncService:
    """Phase 5 — manual pull-request graph synchronisation into SQLite."""
    return PullRequestGraphSyncService(settings, integration)


def lead_time_commit_sync_service(
    settings: Settings = Depends(settings_dependency),
    integration: GitHubIntegrationService = Depends(github_integration_service),
    registry_store: WorkflowRegistryStoreProtocol = Depends(workflow_registry_store),
) -> LeadTimeCommitSyncService:
    """Phase 6 — manual lead-time commit snapshot synchronisation into SQLite."""
    return LeadTimeCommitSyncService(settings, integration, registry_store)


def analytics_sqlite_data_provider(
    settings: Settings = Depends(settings_dependency),
    registry_store: WorkflowRegistryStoreProtocol = Depends(workflow_registry_store),
) -> AnalyticsSqliteDataProvider:
    """Phase 7.0/7.1 — read-only SQLite analytics inputs (not wired to live calc yet)."""
    return AnalyticsSqliteDataProvider(settings, registry_store)


def workflow_registry_service(
    store: WorkflowRegistryStoreProtocol = Depends(workflow_registry_store),
    classifier: DeploymentWorkflowClassifier = Depends(deployment_workflow_classifier),
    catalogue: UnifiedCatalogueService = Depends(unified_catalogue_service),
) -> WorkflowRegistryService:
    """DORA Discovery Phase 3/4 — workflow registry feeding verified DORA configs."""
    return WorkflowRegistryService(store, classifier, catalogue)


def unified_engineering_metrics_service(
    settings: Settings = Depends(settings_dependency),
    integration: GitHubIntegrationService = Depends(github_integration_service),
    catalogue: UnifiedCatalogueService = Depends(unified_catalogue_service),
    registry_store: WorkflowRegistryStoreProtocol = Depends(workflow_registry_store),
) -> UnifiedEngineeringMetricsService:
    return UnifiedEngineeringMetricsService(
        settings, integration, catalogue, registry_store=registry_store
    )


def deployment_service(
    client: GitHubClient = Depends(github_client),
    settings: Settings = Depends(settings_dependency),
    registry_store: WorkflowRegistryStoreProtocol = Depends(workflow_registry_store),
) -> DeploymentService:
    return DeploymentService(client, settings, registry_store=registry_store)


def engineering_metrics_service(
    client: GitHubClient = Depends(github_client),
    settings: Settings = Depends(settings_dependency),
    deployments: DeploymentService = Depends(deployment_service),
    sqlite_provider: AnalyticsSqliteDataProvider = Depends(
        analytics_sqlite_data_provider
    ),
) -> EngineeringMetricsService:
    return EngineeringMetricsService(
        client,
        settings,
        deployments,
        sqlite_provider=sqlite_provider,
    )


def organisation_metrics_service(
    client: GitHubClient = Depends(github_client),
    settings: Settings = Depends(settings_dependency),
    repositories: RepositoryService = Depends(repository_service),
    metrics: EngineeringMetricsService = Depends(engineering_metrics_service),
    deployments: DeploymentService = Depends(deployment_service),
    registry_store: WorkflowRegistryStoreProtocol = Depends(workflow_registry_store),
) -> OrganisationMetricsService:
    """Org-level engineering metrics and deployment history aggregator."""
    return OrganisationMetricsService(
        client,
        settings,
        repository_service=repositories,
        engineering_metrics_service=metrics,
        deployment_service=deployments,
        registry_store=registry_store,
    )
