"""FastAPI dependency injection for the isolated CI provider graph."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends

from app.change_intelligence.persistence.db import (
    ChangeIntelligenceDatabaseError,
    get_ci_session_factory,
)
from app.change_intelligence.persistence.postgres_mapping_review_store import (
    PostgresMappingReviewStore,
)
from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.risk import (
    ChangeRiskAggregationService,
    ChangeRiskAssessmentService,
    RepositoryRiskEvaluatorRegistry,
    create_default_repository_risk_evaluators,
    default_repository_risk_evaluator_thresholds,
)
from app.change_intelligence.schemas.repository_impact import TraversalLimits
from app.change_intelligence.analysis.test_discovery import (
    SnapshotBackedTestDiscoveryProvider,
)
from app.change_intelligence.providers.contracts import (
    ChangeIntelligenceProviders,
    RepositorySnapshotProvider,
)
from app.change_intelligence.providers.data_mode import (
    resolve_ci_data_mode,
    create_providers_for_data_mode,
)
from app.change_intelligence.providers.hybrid_runtime import require_hybrid_github_client
from app.change_intelligence.providers.mock import create_mock_providers
from app.change_intelligence.schemas.ci_validation import ContinuousIntegrationProvider
from app.change_intelligence.schemas.historical_reliability import (
    HistoricalReliabilityProvider,
)
from app.change_intelligence.schemas.test_recommendation import TestDiscoveryProvider
from app.change_intelligence.services.change_analysis import ChangeAnalysisService
from app.change_intelligence.services.context_assembly import ChangeIntelligenceService
from app.change_intelligence.services.mapping_review import MappingReviewService
from app.change_intelligence.services.task_understanding import TaskUnderstandingService
from app.change_intelligence.services.test_discovery import TestDiscoveryService
from app.change_intelligence.services.test_impact_mapping import (
    TestImpactMappingService,
)
from app.change_intelligence.services.test_prioritization import (
    TestPrioritizationService,
)
from app.change_intelligence.services.test_reliability import (
    TestReliabilityAssessmentService,
)
from app.change_intelligence.services.test_pipeline import (
    TestRecommendationPipelineService,
)
from app.change_intelligence.services.test_relationships import (
    TestRelationshipAnalysisService,
)
from app.change_intelligence.services.validation_evidence import (
    ValidationEvidenceService,
)
from app.change_intelligence.services.readiness import ReadinessDecisionService
from app.change_intelligence.storage.mapping_review_store import (
    MappingReviewStoreProtocol,
    create_in_memory_mapping_review_store,
)
from app.clients.github_client import GitHubClient
from app.core.config import Settings, get_settings

_mapping_review_store: MappingReviewStoreProtocol | None = None
_analysis_report_store: object | None = None


def build_change_intelligence_providers(
    *,
    settings: Settings | None = None,
    github_client: GitHubClient | None = None,
    world: str = "unit",
) -> ChangeIntelligenceProviders:
    """Build the provider bundle for the active data mode.

    Hybrid mode requires a live ``github_client`` (or resolves one via the
    secure credential store). Never silently falls back to mock GitHub.
    """
    resolved = settings or get_settings()
    mode = resolve_ci_data_mode(resolved)
    client = github_client
    if mode == "hybrid" and client is None:
        client = require_hybrid_github_client(resolved)
    providers, _provenance = create_providers_for_data_mode(
        world=world,  # type: ignore[arg-type]
        settings=resolved,
        github_client=client,
    )
    return providers


async def get_change_intelligence_providers() -> AsyncIterator[ChangeIntelligenceProviders]:
    """Request-scoped providers from CI_DATA_MODE (default mock unit fixtures).

    Hybrid mode builds a live ``GitHubClient`` from the encrypted credential
    store and closes it when the request finishes. Missing credentials or
    ``CI_HYBRID_REPOSITORY`` raise ``HybridConfigurationError`` (HTTP 422).
    """
    settings = get_settings()
    mode = resolve_ci_data_mode(settings)
    client: GitHubClient | None = None
    try:
        if mode == "hybrid":
            client = require_hybrid_github_client(settings)
        providers, _provenance = create_providers_for_data_mode(
            world="unit",
            settings=settings,
            github_client=client,
        )
        yield providers
    finally:
        if client is not None:
            await client.aclose()


def get_repository_snapshot_provider(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
) -> RepositorySnapshotProvider:
    """Expose the CI repository snapshot provider without a public impact API yet."""
    return providers.repository_snapshot


def get_dependency_extraction_service(
    snapshot_provider: RepositorySnapshotProvider = Depends(
        get_repository_snapshot_provider
    ),
) -> DependencyExtractionService:
    """Internal extraction service — no public HTTP route in Phase 5.3."""
    return DependencyExtractionService(snapshot_provider)


def create_mapping_review_store(
    settings: Settings | None = None,
) -> MappingReviewStoreProtocol:
    """Build the configured mapping-review store (memory or PostgreSQL)."""
    resolved = settings or get_settings()
    backend = resolved.resolved_ci_mapping_store_backend
    if backend == "postgresql":
        # Session factory must already be initialised via init_ci_db().
        try:
            get_ci_session_factory()
        except ChangeIntelligenceDatabaseError as exc:
            raise ChangeIntelligenceDatabaseError(exc.message) from exc
        return PostgresMappingReviewStore()
    return create_in_memory_mapping_review_store()


def get_mapping_review_store(
    settings: Settings = Depends(get_settings),
) -> MappingReviewStoreProtocol:
    global _mapping_review_store
    if _mapping_review_store is None:
        _mapping_review_store = create_mapping_review_store(settings)
    return _mapping_review_store


def reset_mapping_review_store_for_tests(
    store: MappingReviewStoreProtocol | None = None,
) -> MappingReviewStoreProtocol:
    """Replace the singleton; intended for unit tests only."""
    global _mapping_review_store
    _mapping_review_store = store or create_in_memory_mapping_review_store()
    return _mapping_review_store


def get_change_intelligence_service(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
    store: MappingReviewStoreProtocol = Depends(get_mapping_review_store),
) -> ChangeIntelligenceService:
    return ChangeIntelligenceService(providers, mapping_review_store=store)


def get_mapping_review_service(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
    store: MappingReviewStoreProtocol = Depends(get_mapping_review_store),
) -> MappingReviewService:
    return MappingReviewService(providers, store)


def get_change_analysis_service(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
    context_service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> ChangeAnalysisService:
    return ChangeAnalysisService(context_service, providers)


def get_task_understanding_service(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
    context_service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> ChangeAnalysisService:
    """Module 4 HTTP entry. Other analysis routes keep the deterministic reading."""
    from app.llm.factory import build_llm_service

    return ChangeAnalysisService(
        context_service,
        providers,
        task_understanding=TaskUnderstandingService(llm=build_llm_service()),
    )


def get_code_change_analysis_service(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
    context_service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
) -> ChangeAnalysisService:
    """Module 5 HTTP entry. Readiness and other routes keep the deterministic analysis."""
    from app.change_intelligence.services.code_change_analysis import CodeChangeAnalysisEngine
    from app.llm.factory import build_llm_service

    return ChangeAnalysisService(
        context_service,
        providers,
        code_change_analysis=CodeChangeAnalysisEngine(llm=build_llm_service()),
    )


def get_repository_impact_service(
    snapshot_provider: RepositorySnapshotProvider = Depends(
        get_repository_snapshot_provider
    ),
    extraction_service: DependencyExtractionService = Depends(
        get_dependency_extraction_service
    ),
    change_analysis_service: ChangeAnalysisService = Depends(
        get_change_analysis_service
    ),
) -> RepositoryImpactService:
    """Internal repository impact service — no public HTTP route in Phase 5.4."""
    from app.llm.factory import build_llm_service

    return RepositoryImpactService(
        snapshot_provider,
        extraction_service,
        change_analysis_service=change_analysis_service,
        traversal_limits=TraversalLimits(),
        scope_llm=build_llm_service(),
    )


def get_continuous_integration_provider(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
) -> ContinuousIntegrationProvider | None:
    """CI validation evidence provider from the configured bundle.

    The default bundle is the mock bundle. An explicitly configured bundle
    without a CI provider yields ``None`` (not configured), never mock data.
    """
    return providers.continuous_integration


def get_historical_reliability_provider(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
) -> HistoricalReliabilityProvider | None:
    """Historical reliability provider from the configured bundle; never a silent mock."""
    return providers.historical_reliability


def get_test_discovery_provider(
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
    snapshot_provider: RepositorySnapshotProvider = Depends(
        get_repository_snapshot_provider
    ),
) -> TestDiscoveryProvider:
    """AST-only test discovery provider — no public HTTP route in Phase 5.6.2."""
    if providers.test_discovery is not None:
        return providers.test_discovery
    return SnapshotBackedTestDiscoveryProvider(snapshot_provider)


def get_test_discovery_service(
    snapshot_provider: RepositorySnapshotProvider = Depends(
        get_repository_snapshot_provider
    ),
    discovery_provider: TestDiscoveryProvider = Depends(get_test_discovery_provider),
) -> TestDiscoveryService:
    """Internal discovery service — no public HTTP route in Phase 5.6.2."""
    return TestDiscoveryService(
        snapshot_provider, discovery_provider=discovery_provider
    )


def get_test_relationship_service(
    snapshot_provider: RepositorySnapshotProvider = Depends(
        get_repository_snapshot_provider
    ),
    discovery_service: TestDiscoveryService = Depends(get_test_discovery_service),
    extraction_service: DependencyExtractionService = Depends(
        get_dependency_extraction_service
    ),
) -> TestRelationshipAnalysisService:
    """Internal relationship analysis service — no public HTTP route in Phase 5.6.3."""
    return TestRelationshipAnalysisService(
        snapshot_provider,
        discovery_service=discovery_service,
        extraction_service=extraction_service,
    )


def create_test_relationship_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
) -> TestRelationshipAnalysisService:
    """Build the relationship service for tests / internal callers (no FastAPI)."""
    resolved = providers or create_mock_providers()
    snapshot = resolved.repository_snapshot
    discovery_provider = resolved.test_discovery or SnapshotBackedTestDiscoveryProvider(
        snapshot
    )
    return TestRelationshipAnalysisService(
        snapshot,
        discovery_service=TestDiscoveryService(
            snapshot, discovery_provider=discovery_provider
        ),
        extraction_service=DependencyExtractionService(snapshot),
    )


def get_test_impact_mapping_service(
    impact_service: RepositoryImpactService = Depends(get_repository_impact_service),
    discovery_service: TestDiscoveryService = Depends(get_test_discovery_service),
    relationship_service: TestRelationshipAnalysisService = Depends(
        get_test_relationship_service
    ),
) -> TestImpactMappingService:
    """Internal test impact mapper — no public HTTP route in Phase 5.6.4."""
    return TestImpactMappingService(
        impact_service,
        discovery_service,
        relationship_service,
    )


def create_test_impact_mapping_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
) -> TestImpactMappingService:
    """Build the Phase 5.6.4 mapper for tests/internal callers."""
    resolved = providers or create_mock_providers()
    snapshot = resolved.repository_snapshot
    extraction = DependencyExtractionService(snapshot)
    discovery_provider = resolved.test_discovery or SnapshotBackedTestDiscoveryProvider(
        snapshot
    )
    discovery = TestDiscoveryService(
        snapshot, discovery_provider=discovery_provider
    )
    relationships = TestRelationshipAnalysisService(
        snapshot,
        discovery_service=discovery,
        extraction_service=extraction,
    )
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=None,
        traversal_limits=TraversalLimits(),
    )
    return TestImpactMappingService(impact, discovery, relationships)


def get_test_prioritization_service(
    mapping_service: TestImpactMappingService = Depends(
        get_test_impact_mapping_service
    ),
) -> TestPrioritizationService:
    """Internal test recommendation service — no public HTTP route in Phase 5.6.5."""
    return TestPrioritizationService(mapping_service)


def create_test_prioritization_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
) -> TestPrioritizationService:
    """Build the Phase 5.6.5 prioritizer for tests and internal callers."""
    return TestPrioritizationService(
        create_test_impact_mapping_service(providers=providers)
    )


def get_test_reliability_service(
    prioritizer: TestPrioritizationService = Depends(get_test_prioritization_service),
) -> TestReliabilityAssessmentService:
    """Internal reliability assessment — no public HTTP route in Phase 5.6.6."""
    return TestReliabilityAssessmentService(prioritizer)


def create_test_reliability_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
) -> TestReliabilityAssessmentService:
    """Build the Phase 5.6.6 assessor for tests and internal callers."""
    return TestReliabilityAssessmentService(
        create_test_prioritization_service(providers=providers)
    )


def get_test_pipeline_service(
    discovery_service: TestDiscoveryService = Depends(get_test_discovery_service),
    relationship_service: TestRelationshipAnalysisService = Depends(
        get_test_relationship_service
    ),
    impact_service: RepositoryImpactService = Depends(get_repository_impact_service),
    prioritizer: TestPrioritizationService = Depends(get_test_prioritization_service),
    reliability_service: TestReliabilityAssessmentService = Depends(
        get_test_reliability_service
    ),
) -> TestRecommendationPipelineService:
    """Internal end-to-end pipeline — no public HTTP route in Phase 5.6.7."""
    return TestRecommendationPipelineService(
        discovery_service,
        relationship_service,
        impact_service,
        prioritizer,
        reliability_service,
    )


def create_test_pipeline_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
    extraction: DependencyExtractionService | None = None,
) -> TestRecommendationPipelineService:
    """Build the Phase 5.6.7 pipeline for tests and internal callers.

    ``extraction`` lets a caller share one request-scoped extraction service.
    """
    resolved = providers or create_mock_providers()
    snapshot = resolved.repository_snapshot
    extraction = extraction or DependencyExtractionService(snapshot)
    discovery_provider = resolved.test_discovery or SnapshotBackedTestDiscoveryProvider(
        snapshot
    )
    discovery = TestDiscoveryService(
        snapshot, discovery_provider=discovery_provider
    )
    relationships = TestRelationshipAnalysisService(
        snapshot,
        discovery_service=discovery,
        extraction_service=extraction,
    )
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=None,
        traversal_limits=TraversalLimits(),
    )
    prioritizer = TestPrioritizationService(
        TestImpactMappingService(impact, discovery, relationships)
    )
    reliability = TestReliabilityAssessmentService(prioritizer)
    return TestRecommendationPipelineService(
        discovery,
        relationships,
        impact,
        prioritizer,
        reliability,
    )


def get_repository_risk_evaluator_registry(
    include_historical: bool = False,
) -> RepositoryRiskEvaluatorRegistry:
    """Independent dimension evaluators. Historical reliability only when real."""
    return RepositoryRiskEvaluatorRegistry(
        create_default_repository_risk_evaluators(include_historical=include_historical),
        thresholds=default_repository_risk_evaluator_thresholds(),
    )


def get_change_risk_aggregation_service() -> ChangeRiskAggregationService:
    """Phase 5.5.5 overall risk aggregation — no public HTTP route yet."""
    return ChangeRiskAggregationService(get_repository_risk_evaluator_registry())


def get_change_risk_assessment_service(
    impact_service: RepositoryImpactService = Depends(get_repository_impact_service),
    aggregation_service: ChangeRiskAggregationService = Depends(
        get_change_risk_aggregation_service
    ),
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
) -> ChangeRiskAssessmentService:
    """Phase 5.5.6 end-to-end risk orchestration — no public HTTP route yet."""
    return ChangeRiskAssessmentService(
        impact_service,
        aggregation_service,
        continuous_integration=providers.continuous_integration,
        historical_reliability=providers.historical_reliability,
    )


def create_change_risk_assessment_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
    mapping_review_store: MappingReviewStoreProtocol | None = None,
) -> ChangeRiskAssessmentService:
    """Build an orchestrated risk service for tests / internal callers (no FastAPI)."""
    resolved = providers or create_mock_providers()
    snapshot = resolved.repository_snapshot
    extraction = DependencyExtractionService(snapshot)
    context_service = ChangeIntelligenceService(
        resolved,
        mapping_review_store=mapping_review_store or get_mapping_review_store(get_settings()),
    )
    change_analysis = ChangeAnalysisService(context_service, resolved)
    impact = RepositoryImpactService(
        snapshot,
        extraction,
        change_analysis_service=change_analysis,
        traversal_limits=TraversalLimits(),
    )
    aggregation = ChangeRiskAggregationService(
        get_repository_risk_evaluator_registry()
    )
    return ChangeRiskAssessmentService(
        impact,
        aggregation,
        continuous_integration=resolved.continuous_integration,
        historical_reliability=resolved.historical_reliability,
    )


def get_validation_evidence_service(
    continuous_integration: ContinuousIntegrationProvider | None = Depends(
        get_continuous_integration_provider
    ),
    providers: ChangeIntelligenceProviders = Depends(get_change_intelligence_providers),
) -> ValidationEvidenceService:
    """Module 10 validation evidence — internal only, no public HTTP route."""
    return ValidationEvidenceService(
        continuous_integration,
        validation_records=getattr(providers, "validation_evidence", None),
    )


def create_validation_evidence_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
    continuous_integration: ContinuousIntegrationProvider | None = None,
) -> ValidationEvidenceService:
    """Build the Module 10 service for tests and internal callers (no FastAPI)."""
    if continuous_integration is not None:
        return ValidationEvidenceService(continuous_integration)
    resolved = providers or create_mock_providers()
    return ValidationEvidenceService(
        resolved.continuous_integration,
        validation_records=resolved.validation_evidence,
    )


def get_readiness_decision_service(
    context_service: ChangeIntelligenceService = Depends(get_change_intelligence_service),
    change_analysis_service: ChangeAnalysisService = Depends(get_change_analysis_service),
    impact_service: RepositoryImpactService = Depends(get_repository_impact_service),
    risk_service: ChangeRiskAssessmentService = Depends(get_change_risk_assessment_service),
    test_pipeline_service: TestRecommendationPipelineService = Depends(
        get_test_pipeline_service
    ),
    validation_service: ValidationEvidenceService = Depends(
        get_validation_evidence_service
    ),
) -> ReadinessDecisionService:
    """Module 11 readiness decision — internal only, no public HTTP route."""
    return ReadinessDecisionService(
        context_service=context_service,
        change_analysis_service=change_analysis_service,
        impact_service=impact_service,
        risk_service=risk_service,
        test_pipeline_service=test_pipeline_service,
        validation_service=validation_service,
    )


def create_readiness_decision_service(
    *,
    providers: ChangeIntelligenceProviders | None = None,
    mapping_review_store: MappingReviewStoreProtocol | None = None,
) -> ReadinessDecisionService:
    """Build the Module 11 service from existing upstream builders (no FastAPI)."""
    resolved = providers or create_mock_providers()
    store = mapping_review_store or get_mapping_review_store(get_settings())
    context_service = ChangeIntelligenceService(resolved, mapping_review_store=store)
    change_analysis = ChangeAnalysisService(context_service, resolved)
    snapshot = resolved.repository_snapshot
    impact = RepositoryImpactService(
        snapshot,
        DependencyExtractionService(snapshot),
        change_analysis_service=change_analysis,
        traversal_limits=TraversalLimits(),
    )
    return ReadinessDecisionService(
        context_service=context_service,
        change_analysis_service=change_analysis,
        impact_service=impact,
        risk_service=create_change_risk_assessment_service(
            providers=resolved, mapping_review_store=store
        ),
        test_pipeline_service=create_test_pipeline_service(providers=resolved),
        validation_service=create_validation_evidence_service(providers=resolved),
    )


def create_analysis_report_service(
    store: object | None = None,
):
    """Build the internal Module 12 report service.

    There is no FastAPI dependency and no public HTTP route. The service
    stores caller-supplied results; it does not construct upstream services.
    """
    from app.change_intelligence.persistence.memory_analysis_report_store import (
        InMemoryAnalysisReportStore,
    )
    from app.change_intelligence.services.analysis_report import AnalysisReportService

    return AnalysisReportService(store or InMemoryAnalysisReportStore())


def create_analysis_report_store(settings: Settings | None = None):
    """Build the configured Module 12 snapshot store (memory or PostgreSQL)."""
    resolved = settings or get_settings()
    if resolved.resolved_ci_mapping_store_backend == "postgresql":
        from app.change_intelligence.persistence.postgres_analysis_report_store import (
            PostgresAnalysisReportStore,
        )

        get_ci_session_factory()
        return PostgresAnalysisReportStore()
    from app.change_intelligence.persistence.memory_analysis_report_store import (
        InMemoryAnalysisReportStore,
    )

    return InMemoryAnalysisReportStore()


def get_analysis_report_store(settings: Settings | None = None):
    """Process-wide configured snapshot store, so report history survives across runs."""
    global _analysis_report_store
    if _analysis_report_store is None:
        _analysis_report_store = create_analysis_report_store(settings)
    return _analysis_report_store


def reset_analysis_report_store_for_tests(store: object | None = None):
    """Replace the singleton; intended for unit tests only."""
    global _analysis_report_store
    _analysis_report_store = store
    return _analysis_report_store
