"""Phase 5.6.1 — test discovery and recommendation contracts.

Schemas and provider/service protocols only. No discovery, AST parsing,
relationship extraction, recommendation algorithms, or test execution.

Python / pytest / unittest are the v1 contract surface. A filename containing
``test`` does not by itself prove a file is a valid test. Importing a module
does not prove a particular function is tested. Discovery coverage is not
line/branch code coverage. Recommendation priority is not execution status.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class TestFramework(StrEnum):
    """Identified test framework — never inferred solely from a file name."""

    __test__ = False

    PYTEST = "pytest"
    UNITTEST = "unittest"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"


class TestFileDiscoveryStatus(StrEnum):
    """Per-file discovery outcome."""

    __test__ = False

    DISCOVERED = "discovered"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"
    PARSE_FAILED = "parse_failed"
    PARTIALLY_DISCOVERED = "partially_discovered"


class TestCaseKind(StrEnum):
    """Identifiable test unit shape (AST-oriented; not execution)."""

    __test__ = False

    FUNCTION = "function"
    METHOD = "method"
    CLASS = "class"


class TestCaseDiscoveryStatus(StrEnum):
    __test__ = False

    DISCOVERED = "discovered"
    PARTIALLY_DISCOVERED = "partially_discovered"
    PARSE_FAILED = "parse_failed"
    UNSUPPORTED = "unsupported"


class TestDiscoveryStatus(StrEnum):
    """Overall discovery result status.

    ``COMPLETE`` with empty tests means successful discovery found none —
    distinct from ``FAILED`` / ``PARTIAL``.
    """

    __test__ = False

    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"
    EMPTY = "empty"
    NOT_IMPLEMENTED = "not_implemented"


class TestDiscoveryProvenance(StrEnum):
    """Where discovery evidence originated."""

    __test__ = False

    REPOSITORY_SNAPSHOT = "repository_snapshot"
    PATH_INVENTORY = "path_inventory"
    AST_PARSE = "ast_parse"
    FIXTURE = "fixture"
    UNKNOWN = "unknown"


class TestCodeRelationshipType(StrEnum):
    """How a test is associated with production code (evidence-backed)."""

    __test__ = False

    IMPORTS_MODULE = "imports_module"
    REFERENCES_SYMBOL = "references_symbol"
    INSTANTIATES_CLASS = "instantiates_class"
    CALLS_FUNCTION = "calls_function"
    PATH_CONVENTION = "path_convention"
    NAME_HEURISTIC = "name_heuristic"
    EXPLICIT_MARKER = "explicit_marker"
    OTHER = "other"
    # Phase 5.6.3 additive values.
    IMPORTS_SYMBOL = "imports_symbol"
    CALLS_METHOD = "calls_method"


class TestRelationshipTargetKind(StrEnum):
    """Production-code target shape of a relationship (Phase 5.6.3)."""

    __test__ = False

    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"
    UNKNOWN = "unknown"


class TestRelationshipScope(StrEnum):
    """Where in the test file the evidence was attributed (Phase 5.6.3).

    - test_case: inside a test function / test method AST scope
    - test_class: inside a test class but outside any test method
      (e.g. setUp / setup_method / class body)
    - file: module-level or helper scope not attributable to one test
    """

    __test__ = False

    TEST_CASE = "test_case"
    TEST_CLASS = "test_class"
    FILE = "file"


class TestRelationshipObservationKind(StrEnum):
    """Non-production or unresolved observations — never relationships."""

    __test__ = False

    STDLIB_IMPORT = "stdlib_import"
    EXTERNAL_IMPORT = "external_import"
    UNRESOLVED_IMPORT = "unresolved_import"
    AMBIGUOUS_IMPORT = "ambiguous_import"
    UNRESOLVED_IMPORTED_NAME = "unresolved_imported_name"
    DYNAMIC_IMPORT = "dynamic_import"
    UNRESOLVED_REFERENCE = "unresolved_reference"
    AMBIGUOUS_REFERENCE = "ambiguous_reference"
    DYNAMIC_REFERENCE = "dynamic_reference"
    UNSUPPORTED_RECEIVER = "unsupported_receiver"


class TestRelationshipAnalysisStatus(StrEnum):
    """Overall relationship analysis outcome (Phase 5.6.3)."""

    __test__ = False

    COMPLETE = "complete"
    PARTIAL = "partial"
    EMPTY = "empty"
    FAILED = "failed"


class TestRelationshipStrength(StrEnum):
    """Qualitative relationship strength — never numeric.

    - strong: direct, resolved evidence (e.g. confirmed import of target module)
    - weak: heuristic / conventional / partial evidence
    - ambiguous: competing or unclear targets

    A weak relationship must never be stored as strong/confirmed.
    """

    __test__ = False

    STRONG = "strong"
    WEAK = "weak"
    AMBIGUOUS = "ambiguous"


class TestRelationshipResolutionStatus(StrEnum):
    __test__ = False

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    AMBIGUOUS = "ambiguous"
    UNSUPPORTED = "unsupported"


class TestRecommendationConfidence(StrEnum):
    """Qualitative confidence in a recommendation — separate from priority.

    Not a probability that a test will catch a failure. Not code coverage.
    """

    __test__ = False

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"


class TestRecommendationPriority(StrEnum):
    """Recommendation priority — not execution status or test result."""

    __test__ = False

    P0 = "P0"  # Directly related to changed code
    P1 = "P1"  # Related to directly impacted code
    P2 = "P2"  # Related to transitively impacted code
    P3 = "P3"  # Broader regression candidate


class TestRecommendationReasonCode(StrEnum):
    """Machine-readable recommendation rationale codes."""

    __test__ = False

    CHANGED_CODE_DIRECT = "changed_code_direct"
    IMPACTED_CODE_DIRECT = "impacted_code_direct"
    IMPACTED_CODE_TRANSITIVE = "impacted_code_transitive"
    BROADER_REGRESSION = "broader_regression"
    RELATIONSHIP_WEAK = "relationship_weak"
    RELATIONSHIP_AMBIGUOUS = "relationship_ambiguous"
    NO_RELATED_TESTS_FOUND = "no_related_tests_found"
    OTHER = "other"


class TestRecommendationResultStatus(StrEnum):
    """Overall recommendation envelope status.

    ``COMPLETE`` with an empty recommendation list is valid when discovery
    succeeded and no relevant tests were found.
    """

    __test__ = False

    COMPLETE = "complete"
    PARTIAL = "partial"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    FAILED = "failed"
    NOT_IMPLEMENTED = "not_implemented"


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


class TestEvidenceReference(CanonicalContext):
    """Traceable evidence for discovery or relationship claims (by reference)."""

    __test__ = False

    evidence_id: str = Field(min_length=1)
    source_kind: TestDiscoveryProvenance = TestDiscoveryProvenance.UNKNOWN
    reference: str = Field(
        min_length=1,
        description="Opaque id pointing at a path, symbol, finding, or parse site",
    )
    summary: str = Field(min_length=1)
    file_path: str | None = None
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    revision: str | None = None
    explanation: str | None = None


# ---------------------------------------------------------------------------
# Discovery entities
# ---------------------------------------------------------------------------


class TestFile(CanonicalContext):
    """A discovered or candidate test file — name heuristics are not proof."""

    __test__ = False

    test_file_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    path: str = Field(min_length=1)
    discovery_status: TestFileDiscoveryStatus
    framework: TestFramework = TestFramework.UNKNOWN
    language: Literal["python"] = "python"
    provenance: TestDiscoveryProvenance = TestDiscoveryProvenance.UNKNOWN
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str | None = None

    @model_validator(mode="after")
    def _discovered_needs_framework_note(self) -> TestFile:
        if (
            self.discovery_status == TestFileDiscoveryStatus.DISCOVERED
            and self.framework == TestFramework.UNKNOWN
            and not any("framework" in lim.lower() for lim in self.limitations)
        ):
            object.__setattr__(
                self,
                "limitations",
                [
                    *self.limitations,
                    "Discovered file has unknown framework — "
                    "filename alone is not framework proof",
                ],
            )
        return self


class TestCase(CanonicalContext):
    """An identifiable test case (function, method, or class)."""

    __test__ = False

    test_case_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    test_file_id: str = Field(min_length=1)
    file_path: str = Field(min_length=1)
    name: str = Field(min_length=1)
    qualname: str | None = None
    kind: TestCaseKind
    framework: TestFramework
    discovery_status: TestCaseDiscoveryStatus = TestCaseDiscoveryStatus.DISCOVERED
    parent_class_name: str | None = None
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str | None = None


class TestDiscoveryCoverage(CanonicalContext):
    """Discovery completeness — not line/branch code coverage."""

    __test__ = False

    eligible_paths_considered: int = Field(default=0, ge=0)
    test_files_discovered: int = Field(default=0, ge=0)
    test_cases_discovered: int = Field(default=0, ge=0)
    unsupported_files: int = Field(default=0, ge=0)
    unavailable_files: int = Field(default=0, ge=0)
    parse_failures: int = Field(default=0, ge=0)
    partially_discovered_files: int = Field(default=0, ge=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(
        default=(
            "Discovery coverage counts inventory outcomes only — "
            "not executed code coverage"
        ),
        min_length=1,
    )


class TestDiscoveryResult(CanonicalContext):
    """Complete test discovery envelope for one repository revision."""

    __test__ = False

    schema_version: Literal["5.6.1"] = "5.6.1"
    discovery_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: TestDiscoveryStatus
    analyzed_at: datetime | None = None
    test_files: list[TestFile] = Field(default_factory=list)
    test_cases: list[TestCase] = Field(default_factory=list)
    coverage: TestDiscoveryCoverage = Field(default_factory=TestDiscoveryCoverage)
    unsupported_paths: list[str] = Field(default_factory=list)
    unavailable_paths: list[str] = Field(default_factory=list)
    parse_failed_paths: list[str] = Field(default_factory=list)
    provenance: list[TestDiscoveryProvenance] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _empty_vs_failed(self) -> TestDiscoveryResult:
        if self.status == TestDiscoveryStatus.EMPTY and (
            self.test_files or self.test_cases
        ):
            raise ValueError(
                "EMPTY discovery status forbids non-empty test_files/test_cases"
            )
        if self.status == TestDiscoveryStatus.FAILED and not self.limitations:
            raise ValueError("FAILED discovery requires explicit limitations")
        # Repo/revision consistency across children
        for item in self.test_files:
            if item.repository_id != self.repository_id:
                raise ValueError("TestFile.repository_id must match discovery result")
            if item.revision != self.revision:
                raise ValueError("TestFile.revision must match discovery result")
        for case in self.test_cases:
            if case.repository_id != self.repository_id:
                raise ValueError("TestCase.repository_id must match discovery result")
            if case.revision != self.revision:
                raise ValueError("TestCase.revision must match discovery result")
        return self


class TestDiscoveryRequest(CanonicalContext):
    """Request contract for a future test discovery provider/service."""

    __test__ = False

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    paths: list[str] | None = None
    frameworks: list[TestFramework] = Field(
        default_factory=lambda: [TestFramework.PYTEST, TestFramework.UNITTEST]
    )
    explanation: str | None = None


# ---------------------------------------------------------------------------
# Relationships
# ---------------------------------------------------------------------------


class TestCodeRelationship(CanonicalContext):
    """Relationship between a test and production code.

    Importing a module does not prove a particular function is tested.
    Weak evidence must use strength=weak — never strong.
    """

    __test__ = False

    relationship_id: str = Field(min_length=1)
    # Optional only for file-scope relationships (Phase 5.6.3); see validator.
    test_case_id: str | None = Field(default=None, min_length=1)
    test_file_id: str | None = None
    target_file_path: str | None = None
    target_module_id: str | None = None
    target_symbol_id: str | None = None
    target_symbol_name: str | None = None
    relationship_type: TestCodeRelationshipType
    strength: TestRelationshipStrength
    resolution_status: TestRelationshipResolutionStatus
    confidence: TestRecommendationConfidence = TestRecommendationConfidence.LOW
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    # Phase 5.6.3 additive fields.
    scope: TestRelationshipScope = TestRelationshipScope.TEST_CASE
    target_kind: TestRelationshipTargetKind = TestRelationshipTargetKind.UNKNOWN
    test_file_path: str | None = None

    @model_validator(mode="after")
    def _scope_rules(self) -> TestCodeRelationship:
        if self.scope == TestRelationshipScope.FILE:
            if self.test_case_id is not None:
                raise ValueError("file-scope relationships must not set test_case_id")
            if not self.test_file_id:
                raise ValueError("file-scope relationships require test_file_id")
        elif self.test_case_id is None:
            raise ValueError(
                "test_case / test_class scope relationships require test_case_id"
            )
        if (
            self.target_kind == TestRelationshipTargetKind.MODULE
            and self.target_symbol_id is not None
        ):
            raise ValueError("module-target relationships must not set target_symbol_id")
        return self

    @model_validator(mode="after")
    def _strength_resolution_rules(self) -> TestCodeRelationship:
        if (
            self.strength == TestRelationshipStrength.STRONG
            and self.resolution_status
            in {
                TestRelationshipResolutionStatus.UNRESOLVED,
                TestRelationshipResolutionStatus.AMBIGUOUS,
            }
        ):
            raise ValueError(
                "strong relationships require resolved resolution_status "
                "(weak/ambiguous must not be represented as strong)"
            )
        if (
            self.strength == TestRelationshipStrength.AMBIGUOUS
            and self.resolution_status == TestRelationshipResolutionStatus.RESOLVED
            and not any("ambiguous" in lim.lower() for lim in self.limitations)
        ):
            raise ValueError(
                "ambiguous strength with resolved status requires an explicit limitation"
            )
        if (
            self.relationship_type == TestCodeRelationshipType.IMPORTS_MODULE
            and self.target_symbol_id
            and self.strength == TestRelationshipStrength.STRONG
            and not any(
                "function" in lim.lower() or "symbol" in lim.lower()
                for lim in self.limitations
            )
        ):
            # Soft guidance encoded as required limitation when claiming strong
            # import→symbol linkage would overclaim; callers should use
            # REFERENCES_SYMBOL / CALLS_FUNCTION for symbol claims.
            raise ValueError(
                "IMPORTS_MODULE must not claim a strong symbol-level target; "
                "use REFERENCES_SYMBOL/CALLS_FUNCTION or omit target_symbol_id"
            )
        return self


class TestRelationshipObservation(CanonicalContext):
    """Unresolved / ambiguous / non-production observation (Phase 5.6.3).

    Observations are never production-code relationships and never imply
    that production code is exercised.
    """

    __test__ = False

    observation_id: str = Field(min_length=1)
    kind: TestRelationshipObservationKind
    scope: TestRelationshipScope
    test_file_id: str = Field(min_length=1)
    test_file_path: str = Field(min_length=1)
    test_case_id: str | None = None
    resolution_status: TestRelationshipResolutionStatus
    confidence: TestRecommendationConfidence = TestRecommendationConfidence.NONE
    name: str | None = None
    module_name: str | None = None
    line: int | None = Field(default=None, ge=1)
    column: int | None = Field(default=None, ge=0)
    expression: str | None = None
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _scope_rules(self) -> TestRelationshipObservation:
        if self.scope == TestRelationshipScope.FILE and self.test_case_id is not None:
            raise ValueError("file-scope observations must not set test_case_id")
        if self.scope != TestRelationshipScope.FILE and self.test_case_id is None:
            raise ValueError("test-scoped observations require test_case_id")
        return self


class TestRelationshipCoverage(CanonicalContext):
    """Relationship-analysis completeness counts — not code coverage."""

    __test__ = False

    test_files_considered: int = Field(default=0, ge=0)
    test_files_analyzed: int = Field(default=0, ge=0)
    test_files_without_extraction: int = Field(default=0, ge=0)
    test_cases_considered: int = Field(default=0, ge=0)
    test_cases_with_relationships: int = Field(default=0, ge=0)
    test_cases_without_relationships: int = Field(default=0, ge=0)
    test_level_relationships: int = Field(default=0, ge=0)
    class_level_relationships: int = Field(default=0, ge=0)
    file_level_relationships: int = Field(default=0, ge=0)
    unresolved_observations: int = Field(default=0, ge=0)
    ambiguous_observations: int = Field(default=0, ge=0)
    external_or_stdlib_observations: int = Field(default=0, ge=0)
    dynamic_observations: int = Field(default=0, ge=0)
    test_support_references_skipped: int = Field(default=0, ge=0)
    non_production_references_skipped: int = Field(default=0, ge=0)
    production_modules_indexed: int = Field(default=0, ge=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(
        default=(
            "Relationship coverage counts static analysis outcomes only — "
            "not executed or measured code coverage"
        ),
        min_length=1,
    )


class TestRelationshipAnalysisRequest(CanonicalContext):
    __test__ = False

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    test_paths: list[str] | None = None
    explanation: str | None = None


class TestRelationshipAnalysisResult(CanonicalContext):
    """Static test↔production relationship envelope (Phase 5.6.3)."""

    __test__ = False

    schema_version: Literal["5.6.3"] = "5.6.3"
    analysis_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: TestRelationshipAnalysisStatus
    analyzed_at: datetime | None = None
    discovery_id: str | None = None
    discovery_status: TestDiscoveryStatus | None = None
    extraction_id: str | None = None
    relationships: list[TestCodeRelationship] = Field(default_factory=list)
    observations: list[TestRelationshipObservation] = Field(default_factory=list)
    coverage: TestRelationshipCoverage = Field(default_factory=TestRelationshipCoverage)
    provenance: list[TestDiscoveryProvenance] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _status_rules(self) -> TestRelationshipAnalysisResult:
        if self.status == TestRelationshipAnalysisStatus.FAILED and not self.limitations:
            raise ValueError("FAILED relationship analysis requires limitations")
        if self.status == TestRelationshipAnalysisStatus.EMPTY and (
            self.relationships or self.observations
        ):
            raise ValueError("EMPTY relationship analysis forbids children")
        for rel in self.relationships:
            if rel.resolution_status != TestRelationshipResolutionStatus.RESOLVED:
                raise ValueError(
                    "relationships must be resolved; unresolved/ambiguous evidence "
                    "belongs in observations"
                )
        return self


# ---------------------------------------------------------------------------
# Recommendations
# ---------------------------------------------------------------------------


class TestRecommendation(CanonicalContext):
    """One explainable test recommendation (not an execution result)."""

    __test__ = False

    recommendation_id: str = Field(min_length=1)
    test_case_id: str | None = None
    test_file_id: str | None = None
    recommended_test_path: str = Field(min_length=1)
    priority: TestRecommendationPriority
    reason_code: TestRecommendationReasonCode
    reason: str = Field(min_length=1)
    related_changed_paths: list[str] = Field(default_factory=list)
    related_impacted_paths: list[str] = Field(default_factory=list)
    relationship_ids: list[str] = Field(default_factory=list)
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    confidence: TestRecommendationConfidence = TestRecommendationConfidence.LOW
    limitations: list[str] = Field(default_factory=list)
    explanation: str | None = None

    @model_validator(mode="after")
    def _requires_candidate_or_path(self) -> TestRecommendation:
        if not self.test_case_id and not self.test_file_id:
            # Path-only candidates allowed (e.g. missing-test gaps) but must say so.
            if not any("candidate" in lim.lower() or "missing" in lim.lower() for lim in self.limitations):
                raise ValueError(
                    "Recommendations without test_case_id/test_file_id require a "
                    "limitation describing the missing candidate"
                )
        return self


class TestRecommendationCoverage(CanonicalContext):
    """Discovery + recommendation completeness — not executed code coverage."""

    __test__ = False

    eligible_repository_files: int = Field(default=0, ge=0)
    discovered_test_files: int = Field(default=0, ge=0)
    unsupported_test_files: int = Field(default=0, ge=0)
    unavailable_test_files: int = Field(default=0, ge=0)
    parse_failures: int = Field(default=0, ge=0)
    tests_with_resolved_relationships: int = Field(default=0, ge=0)
    tests_with_ambiguous_relationships: int = Field(default=0, ge=0)
    tests_with_unresolved_relationships: int = Field(default=0, ge=0)
    changed_files_without_discovered_tests: int = Field(default=0, ge=0)
    impacted_modules_without_discovered_tests: int = Field(default=0, ge=0)
    recommendations_emitted: int = Field(default=0, ge=0)
    # Optional ratios in [0, 1] — qualitative completeness aids, not coverage %.
    discovery_completeness_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    relationship_resolution_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(
        default=(
            "Recommendation coverage describes discovery/relationship completeness, "
            "not line or branch code coverage"
        ),
        min_length=1,
    )


class TestRecommendationResult(CanonicalContext):
    """Unified future output of the Test Recommendation Engine."""

    __test__ = False

    schema_version: Literal["5.6.1"] = "5.6.1"
    result_id: str = Field(min_length=1)
    status: TestRecommendationResultStatus
    analyzed_at: datetime | None = None
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    base_revision: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    impact_analysis_id: str | None = None
    discovery_id: str | None = None

    recommendations: list[TestRecommendation] = Field(default_factory=list)
    discovery: TestDiscoveryResult | None = None
    relationships: list[TestCodeRelationship] = Field(default_factory=list)
    coverage: TestRecommendationCoverage = Field(
        default_factory=TestRecommendationCoverage
    )
    overall_confidence: TestRecommendationConfidence = (
        TestRecommendationConfidence.NONE
    )
    evidence: list[TestEvidenceReference] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _status_rules(self) -> TestRecommendationResult:
        if (
            self.status == TestRecommendationResultStatus.COMPLETE
            and not self.recommendations
            and not any(
                "no relevant" in lim.lower() or "empty" in lim.lower()
                for lim in self.limitations
            )
            and "no relevant" not in self.explanation.lower()
            and "empty" not in self.explanation.lower()
            and "none found" not in self.explanation.lower()
        ):
            raise ValueError(
                "COMPLETE results with zero recommendations require an explanation "
                "or limitation stating that discovery succeeded with no relevant tests"
            )
        if self.discovery is not None:
            if self.discovery.repository_id != self.repository_id:
                raise ValueError("discovery.repository_id must match result")
            if self.discovery.revision != self.revision:
                raise ValueError("discovery.revision must match result")
        return self


class TestRecommendationRequest(CanonicalContext):
    """Input contract for the future Test Recommendation Engine.

    Carries references / opaque handles; callers supply discovery and impact
    payloads via the service layer. No algorithms in Phase 5.6.1.
    """

    __test__ = False

    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    base_revision: str | None = None
    pull_request_number: int | None = Field(default=None, ge=1)
    impact_analysis_id: str | None = None
    discovery_id: str | None = None
    include_transitive_impact: bool = True
    explanation: str | None = None


# ---------------------------------------------------------------------------
# Provider / service protocols (unimplemented in 5.6.1)
# ---------------------------------------------------------------------------


@runtime_checkable
class TestDiscoveryProvider(Protocol):
    """Provider-neutral test discovery boundary.

    Implementations may read repository snapshots / path inventories via
    existing ``RepositorySnapshotProvider`` interfaces. Must not execute tests
    or import repository modules under test.
    """

    __test__ = False

    async def discover_tests(
        self, request: TestDiscoveryRequest
    ) -> TestDiscoveryResult: ...


@runtime_checkable
class TestRelationshipAnalyzer(Protocol):
    """Phase 5.6.3 static test↔production relationship analysis boundary."""

    __test__ = False

    async def analyze_relationships(
        self, request: TestRelationshipAnalysisRequest
    ) -> TestRelationshipAnalysisResult: ...


@runtime_checkable
class TestRecommendationEngine(Protocol):
    """Future deterministic Test Recommendation Engine.

    Accepts change/impact context plus discovery and relationship evidence and
    returns ``TestRecommendationResult``. Phase 5.6.1 defines the contract only.
    """

    __test__ = False

    async def recommend(
        self, request: TestRecommendationRequest
    ) -> TestRecommendationResult: ...
