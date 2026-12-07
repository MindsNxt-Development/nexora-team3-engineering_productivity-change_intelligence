"""Phase 5.3–5.6 structural analysis, impact, risk, and test discovery."""

from app.change_intelligence.analysis.extraction_service import (
    DependencyExtractionService,
)
from app.change_intelligence.analysis.impact_service import RepositoryImpactService
from app.change_intelligence.analysis.risk import (
    ChangeRiskAggregationService,
    ChangeRiskAssessmentService,
    RepositoryRiskEvaluatorRegistry,
    create_default_repository_risk_evaluators,
)
from app.change_intelligence.analysis.test_discovery import (
    PythonTestDiscoveryEngine,
    SnapshotBackedTestDiscoveryProvider,
    is_conventional_test_file_path,
)
from app.change_intelligence.analysis.test_impact_mapping import map_test_impact
from app.change_intelligence.analysis.test_prioritization import (
    classify_priority,
    evidence_points,
    prioritize_tests,
)
from app.change_intelligence.analysis.test_reliability import assess_test_reliability
from app.change_intelligence.analysis.test_relationships import (
    build_test_code_relationships,
    is_test_support_path,
)

__all__ = [
    "ChangeRiskAggregationService",
    "ChangeRiskAssessmentService",
    "DependencyExtractionService",
    "PythonTestDiscoveryEngine",
    "RepositoryImpactService",
    "RepositoryRiskEvaluatorRegistry",
    "SnapshotBackedTestDiscoveryProvider",
    "assess_test_reliability",
    "build_test_code_relationships",
    "classify_priority",
    "evidence_points",
    "create_default_repository_risk_evaluators",
    "is_conventional_test_file_path",
    "is_test_support_path",
    "map_test_impact",
    "prioritize_tests",
]
