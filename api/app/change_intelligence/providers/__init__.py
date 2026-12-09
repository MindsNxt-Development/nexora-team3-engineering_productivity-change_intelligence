"""Provider interfaces and deterministic development implementations."""

from app.change_intelligence.providers.contracts import (
    ChangeIntelligenceProviders,
    OrganizationProvider,
    ProjectTaskProvider,
    PullRequestProvider,
    ReferenceResolution,
    RepositorySnapshotProvider,
)
from app.change_intelligence.providers.errors import (
    ProviderError,
    ProviderUnavailableError,
)
from app.change_intelligence.providers.data_mode import (
    CiDataMode,
    DataModeProvenance,
    create_hybrid_providers,
    create_mock_mode_providers,
    create_providers_for_data_mode,
    data_source_label,
    describe_data_mode,
    resolve_ci_data_mode,
)
from app.change_intelligence.providers.github_live import (
    LivePullRequestProvider,
    create_live_pull_request_provider,
)
from app.change_intelligence.providers.github_live_checks import (
    LiveContinuousIntegrationProvider,
    create_live_continuous_integration_provider,
)
from app.change_intelligence.providers.github_live_snapshot import (
    LiveRepositorySnapshotProvider,
    create_live_repository_snapshot_provider,
)
from app.change_intelligence.providers.hybrid_mapping import (
    HybridMappedProjectTaskProvider,
    HybridPrTaskMapping,
    HybridPrTaskMappingEntry,
    parse_hybrid_pr_task_mapping,
)
from app.change_intelligence.providers.hybrid_runtime import (
    HybridConfigurationError,
    assert_hybrid_github_client,
    require_hybrid_github_client,
    require_hybrid_repository,
)
from app.change_intelligence.providers.mock import create_mock_providers
from app.change_intelligence.providers.mock_repository_snapshot import (
    MockRepositorySnapshotProvider,
    SNAPSHOT_BASE_REVISION,
    SNAPSHOT_HEAD_REVISION,
    SNAPSHOT_REPOSITORY_ID,
)
from app.change_intelligence.schemas.repository_snapshot import (
    RepositoryPathInventoryRequest,
    RepositoryPathInventoryResult,
)

__all__ = [
    "ChangeIntelligenceProviders",
    "CiDataMode",
    "DataModeProvenance",
    "HybridConfigurationError",
    "HybridMappedProjectTaskProvider",
    "HybridPrTaskMapping",
    "HybridPrTaskMappingEntry",
    "LiveContinuousIntegrationProvider",
    "assert_hybrid_github_client",
    "LivePullRequestProvider",
    "LiveRepositorySnapshotProvider",
    "MockRepositorySnapshotProvider",
    "OrganizationProvider",
    "ProjectTaskProvider",
    "PullRequestProvider",
    "ProviderError",
    "ProviderUnavailableError",
    "ReferenceResolution",
    "RepositoryPathInventoryRequest",
    "RepositoryPathInventoryResult",
    "RepositorySnapshotProvider",
    "SNAPSHOT_BASE_REVISION",
    "SNAPSHOT_HEAD_REVISION",
    "SNAPSHOT_REPOSITORY_ID",
    "create_hybrid_providers",
    "create_live_continuous_integration_provider",
    "create_live_pull_request_provider",
    "create_live_repository_snapshot_provider",
    "create_mock_mode_providers",
    "create_mock_providers",
    "create_providers_for_data_mode",
    "data_source_label",
    "describe_data_mode",
    "parse_hybrid_pr_task_mapping",
    "require_hybrid_github_client",
    "require_hybrid_repository",
    "resolve_ci_data_mode",
]
