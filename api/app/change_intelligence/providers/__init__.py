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
    "create_mock_providers",
]
