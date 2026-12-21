"""Change Intelligence data-mode selection (Hybrid POC).

``mock`` (default) injects deterministic fixtures only.
``hybrid`` keeps mock Team 1 / Team 2 and requires a live ``GitHubClient`` for
PRs, repository snapshots, and Checks, plus an explicit PR→mock-task mapping
overlay. Missing credentials or repository config raise — never silent mock
GitHub fallback.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from app.change_intelligence.providers.contracts import ChangeIntelligenceProviders
from app.change_intelligence.providers.hybrid_mapping import (
    HybridMappedProjectTaskProvider,
    HybridPrTaskMapping,
)
from app.change_intelligence.providers.hybrid_runtime import (
    assert_hybrid_github_client,
    require_hybrid_pr_task_mapping,
    require_hybrid_repository,
)
from app.change_intelligence.providers.mock import create_mock_providers
from app.core.config import Settings, get_settings

if TYPE_CHECKING:
    from app.change_intelligence.providers.e2e_checkout_fixture import (
        CheckoutSourceRecords,
        E2ECheckoutOptions,
    )
    from app.clients.github_client import GitHubClient

CiDataMode = Literal["mock", "hybrid"]
ProviderWorld = Literal["unit", "poc"]
SourceBacking = Literal["mock", "live"]


@dataclass(frozen=True)
class DataModeProvenance:
    """Which systems back the current provider bundle."""

    data_mode: CiDataMode
    team1: SourceBacking
    team2: SourceBacking
    github: SourceBacking
    github_live_ready: bool
    provider_world: ProviderWorld
    hybrid_repository: str | None
    summary: str

    def as_dict(self) -> dict[str, object]:
        return {
            "data_mode": self.data_mode,
            "team1": self.team1,
            "team2": self.team2,
            "github": self.github,
            "github_live_ready": self.github_live_ready,
            "provider_world": self.provider_world,
            "hybrid_repository": self.hybrid_repository,
            "summary": self.summary,
        }


def resolve_ci_data_mode(settings: Settings | None = None) -> CiDataMode:
    """Normalize settings to a supported data mode."""
    resolved = (settings or get_settings()).resolved_ci_data_mode
    return resolved  # type: ignore[return-value]


def parse_request_ci_data_mode(
    raw: str | None,
    *,
    settings: Settings | None = None,
) -> CiDataMode:
    """Resolve an optional request override without mutating ``CI_DATA_MODE``.

    ``None`` / blank → process settings (``CI_DATA_MODE``). Explicit ``mock`` /
    ``hybrid`` select that mode for the request only. Invalid values raise
    ``ValueError`` so the API can return 422 without falling back silently.
    """
    if raw is None:
        return resolve_ci_data_mode(settings)
    cleaned = raw.strip().lower()
    if not cleaned:
        return resolve_ci_data_mode(settings)
    if cleaned not in {"mock", "hybrid"}:
        raise ValueError("data_mode must be one of: mock, hybrid.")
    return cleaned  # type: ignore[return-value]


def describe_data_mode(
    mode: CiDataMode,
    *,
    world: ProviderWorld = "unit",
    hybrid_repository: str | None = None,
    github_live: bool = False,
) -> DataModeProvenance:
    """Describe source backing for the selected mode."""
    repo = (hybrid_repository or "").strip() or None
    if mode == "hybrid":
        if github_live:
            return DataModeProvenance(
                data_mode="hybrid",
                team1="mock",
                team2=(
                    "live"
                    if (get_settings().ci_task_provider or "mock").strip().lower()
                    == "monday"
                    else "mock"
                ),
                github="live",
                github_live_ready=True,
                provider_world=world,
                hybrid_repository=repo,
                summary=(
                    "Hybrid mode. Team 1 remains mock; Team 2 is mock unless "
                    "CI_TASK_PROVIDER=monday. GitHub uses live PR, snapshot "
                    "(Contents/Trees), and Checks adapters. PR→task links use "
                    "an explicit task id in the pull request, then a requested "
                    "task id, then the configured map as a fallback. "
                    "History/test fixtures may remain mock."
                ),
            )
        return DataModeProvenance(
            data_mode="hybrid",
            team1="mock",
            team2="mock",
            github="mock",
            github_live_ready=False,
            provider_world=world,
            hybrid_repository=repo,
            summary=(
                "Hybrid mode selected without a GitHub client. Team 1 / Team 2 "
                "use mock providers with the hybrid mapping overlay; GitHub "
                "remains mock until a live client is supplied."
            ),
        )
    return DataModeProvenance(
        data_mode="mock",
        team1="mock",
        team2="mock",
        github="mock",
        github_live_ready=False,
        provider_world=world,
        hybrid_repository=None,
        summary=(
            "Mock mode. Team 1, Team 2, and GitHub all use deterministic "
            "local fixtures (unit mock world or Shopcore POC e2e records)."
        ),
    )


def create_mock_mode_providers(
    *,
    world: ProviderWorld = "unit",
    options: E2ECheckoutOptions | None = None,
    records: CheckoutSourceRecords | None = None,
) -> ChangeIntelligenceProviders:
    """Providers for Mode A (mock)."""
    if world == "poc":
        # Lazy import avoids a providers package circular import via analysis services.
        from app.change_intelligence.providers.e2e_checkout_fixture import (
            create_e2e_checkout_providers,
        )

        return create_e2e_checkout_providers(options, records=records)
    if (get_settings().ci_task_provider or "mock").strip().lower() == "monday":
        from app.change_intelligence.providers.monday_tasks import (
            MondayProjectTaskProvider,
        )

        providers = create_mock_providers()
        return replace(providers, project_task=MondayProjectTaskProvider())
    return create_mock_providers()


def create_hybrid_providers(
    *,
    world: ProviderWorld = "unit",
    options: E2ECheckoutOptions | None = None,
    records: CheckoutSourceRecords | None = None,
    github_client: GitHubClient | None = None,
    pr_task_mapping: HybridPrTaskMapping | None = None,
    settings: Settings | None = None,
) -> ChangeIntelligenceProviders:
    """Providers for Mode B (hybrid): mock Team 1/2 + required live GitHub.

    ``github_client`` is mandatory — hybrid never falls back to mock GitHub.
    Live adapters cover pull requests, repository snapshots, and Checks.
    History / validation-record fixtures may remain mock. Task association
    prefers an explicit task id in the pull request, then the configured map.
    """
    resolved_settings = settings or get_settings()
    client = assert_hybrid_github_client(github_client)
    repository = require_hybrid_repository(resolved_settings)

    base = create_mock_mode_providers(world=world, options=options, records=records)
    mapping = pr_task_mapping
    if mapping is None:
        mapping = require_hybrid_pr_task_mapping(resolved_settings)
    task_source = base.project_task
    if (resolved_settings.ci_task_provider or "mock").strip().lower() == "monday":
        from app.change_intelligence.providers.monday_tasks import (
            MondayProjectTaskProvider,
        )

        task_source = MondayProjectTaskProvider()
    project_task = HybridMappedProjectTaskProvider(task_source, mapping)

    from app.change_intelligence.providers.github_live import (
        create_live_pull_request_provider,
    )
    from app.change_intelligence.providers.github_live_checks import (
        create_live_continuous_integration_provider,
        parse_required_checks,
    )
    from app.change_intelligence.providers.github_live_snapshot import (
        create_live_repository_snapshot_provider,
    )

    live_pr = create_live_pull_request_provider(
        client,
        organisation=client.organisation or repository.split("/", 1)[0],
        repository_full_names=(repository,),
    )
    live_snapshot = create_live_repository_snapshot_provider(client)
    # Discovery must use the live snapshot provider (not mock inventory) so
    # Module 9 evidence matches the hybrid repository. Candidate Contents
    # fetches are capped inside SnapshotBackedTestDiscoveryProvider.
    from app.change_intelligence.analysis.test_discovery import (
        SnapshotBackedTestDiscoveryProvider,
    )

    # Cap Contents snapshots of conventional test files. This private repo has
    # 400+ test_*.py paths; unbounded/high caps dominate Modules 1–12 wall time.
    live_discovery = SnapshotBackedTestDiscoveryProvider(
        live_snapshot, max_snapshot_candidates=40
    )
    return ChangeIntelligenceProviders(
        organization=base.organization,
        project_task=project_task,
        pull_request=live_pr,
        repository_snapshot=live_snapshot,
        continuous_integration=create_live_continuous_integration_provider(
            client,
            required_checks=parse_required_checks(resolved_settings.required_checks),
        ),
        historical_reliability=base.historical_reliability,
        test_discovery=live_discovery,
        validation_evidence=base.validation_evidence,
    )


def create_providers_for_data_mode(
    mode: CiDataMode | None = None,
    *,
    world: ProviderWorld = "unit",
    options: E2ECheckoutOptions | None = None,
    records: CheckoutSourceRecords | None = None,
    settings: Settings | None = None,
    github_client: GitHubClient | None = None,
    pr_task_mapping: HybridPrTaskMapping | None = None,
) -> tuple[ChangeIntelligenceProviders, DataModeProvenance]:
    """Select the provider bundle for the active data mode.

    Hybrid mode requires a live ``github_client`` and ``CI_HYBRID_REPOSITORY``.
    """
    resolved_settings = settings or get_settings()
    resolved_mode = mode or resolve_ci_data_mode(resolved_settings)
    if resolved_mode == "hybrid":
        repository = require_hybrid_repository(resolved_settings)
        providers = create_hybrid_providers(
            world=world,
            options=options,
            records=records,
            github_client=github_client,
            pr_task_mapping=pr_task_mapping,
            settings=resolved_settings,
        )
        provenance = describe_data_mode(
            "hybrid",
            world=world,
            hybrid_repository=repository,
            github_live=True,
        )
        return providers, provenance

    provenance = describe_data_mode(
        "mock",
        world=world,
        hybrid_repository=None,
        github_live=False,
    )
    providers = create_mock_mode_providers(
        world=world, options=options, records=records
    )
    return providers, provenance


def data_source_label(provenance: DataModeProvenance) -> str:
    """Human-readable dashboard / status label for the active mode."""
    if provenance.data_mode == "hybrid":
        return (
            "Hybrid mode: mock Team 1 / Team 2 + live GitHub "
            "(PRs, snapshots, Checks; explicit PR→task mapping)"
        )
    if provenance.provider_world == "poc":
        return (
            "Shopcore mock source records (Team 1, Team 2, GitHub, CI, history) "
            "via AcceptancePipelineService"
        )
    return (
        "Unit mock source records (Team 1, Team 2, GitHub) via create_mock_providers"
    )
