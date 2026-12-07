"""Phase 5.6.4 — deterministic test impact mapping contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.impact import (
    DependencyPathHop,
    ImpactEvidenceReference,
)
from app.change_intelligence.schemas.test_recommendation import (
    TestCodeRelationshipType,
    TestDiscoveryStatus,
    TestEvidenceReference,
    TestRecommendationConfidence,
    TestRelationshipAnalysisStatus,
    TestRelationshipObservation,
    TestRelationshipScope,
    TestRelationshipTargetKind,
)


class TestImpactType(StrEnum):
    __test__ = False

    DIRECT = "direct"
    TRANSITIVE = "transitive"


class TestImpactMappingStatus(StrEnum):
    __test__ = False

    COMPLETE = "complete"
    PARTIAL = "partial"
    EMPTY = "empty"
    FAILED = "failed"


class TestImpactMapping(CanonicalContext):
    """One evidence-backed test-scope ↔ impacted production target mapping."""

    __test__ = False

    mapping_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    test_file_id: str = Field(min_length=1)
    test_file_path: str = Field(min_length=1)
    test_case_id: str | None = None
    test_name: str | None = None
    test_qualname: str | None = None
    scope: TestRelationshipScope

    target_file_path: str = Field(min_length=1)
    target_module_id: str | None = None
    target_symbol_id: str | None = None
    target_symbol_name: str | None = None
    target_kind: TestRelationshipTargetKind

    impact_type: TestImpactType
    relationship_id: str = Field(min_length=1)
    relationship_type: TestCodeRelationshipType
    impact_finding_id: str | None = None
    changed_path: str | None = None
    confidence: TestRecommendationConfidence

    relationship_evidence: list[TestEvidenceReference] = Field(default_factory=list)
    impact_evidence: list[ImpactEvidenceReference] = Field(default_factory=list)
    dependency_path: list[DependencyPathHop] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _scope_and_target_rules(self) -> TestImpactMapping:
        if self.scope == TestRelationshipScope.FILE and self.test_case_id is not None:
            raise ValueError("file-scope mappings must not set test_case_id")
        if self.scope != TestRelationshipScope.FILE and self.test_case_id is None:
            raise ValueError("test/class-scope mappings require test_case_id")
        if (
            self.target_kind == TestRelationshipTargetKind.MODULE
            and self.target_symbol_id is not None
        ):
            raise ValueError("module mappings must not set target_symbol_id")
        if self.impact_type == TestImpactType.TRANSITIVE:
            if self.impact_finding_id is None:
                raise ValueError("transitive mappings require impact_finding_id")
            if not self.dependency_path and not any(
                "path" in limitation.lower() for limitation in self.limitations
            ):
                raise ValueError(
                    "transitive mapping without dependency_path requires a limitation"
                )
        return self


class TestImpactMappingCoverage(CanonicalContext):
    """Static mapping completeness — never execution or line coverage."""

    __test__ = False

    discovery_status: TestDiscoveryStatus | None = None
    relationship_status: TestRelationshipAnalysisStatus | None = None
    repository_impact_status: str | None = None
    repository_inventory_incomplete: bool = False
    traversal_incomplete: bool = False
    mappings_emitted: int = Field(default=0, ge=0)
    direct_mappings: int = Field(default=0, ge=0)
    transitive_mappings: int = Field(default=0, ge=0)
    test_case_mappings: int = Field(default=0, ge=0)
    test_class_mappings: int = Field(default=0, ge=0)
    file_mappings: int = Field(default=0, ge=0)
    relationships_considered: int = Field(default=0, ge=0)
    relationships_mapped: int = Field(default=0, ge=0)
    unresolved_observations_retained: int = Field(default=0, ge=0)
    missing_dependency_paths: int = Field(default=0, ge=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(
        default=(
            "Counts describe static impact-mapping completeness only — "
            "not test execution or measured code coverage"
        ),
        min_length=1,
    )


class TestImpactMappingRequest(CanonicalContext):
    __test__ = False

    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    head_revision: str = Field(min_length=1)
    test_paths: list[str] | None = None
    explanation: str | None = None


class TestImpactMappingResult(CanonicalContext):
    __test__ = False

    schema_version: Literal["5.6.4"] = "5.6.4"
    result_id: str = Field(min_length=1)
    repository_id: str = Field(min_length=1)
    base_revision: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    status: TestImpactMappingStatus
    analyzed_at: datetime | None = None
    impact_analysis_id: str | None = None
    discovery_id: str | None = None
    relationship_analysis_id: str | None = None
    mappings: list[TestImpactMapping] = Field(default_factory=list)
    unmapped_observations: list[TestRelationshipObservation] = Field(
        default_factory=list
    )
    coverage: TestImpactMappingCoverage = Field(
        default_factory=TestImpactMappingCoverage
    )
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def _status_rules(self) -> TestImpactMappingResult:
        if self.status == TestImpactMappingStatus.FAILED and not self.limitations:
            raise ValueError("FAILED mapping requires explicit limitations")
        if self.status == TestImpactMappingStatus.EMPTY and (
            self.mappings or self.unmapped_observations
        ):
            raise ValueError("EMPTY mapping result forbids children")
        if self.status == TestImpactMappingStatus.COMPLETE and not self.mappings:
            raise ValueError("zero mappings must use EMPTY, PARTIAL, or FAILED")
        for mapping in self.mappings:
            if mapping.repository_id != self.repository_id:
                raise ValueError("mapping repository_id must match result")
            if mapping.revision != self.revision:
                raise ValueError("mapping revision must match result")
        return self


@runtime_checkable
class TestImpactMapper(Protocol):
    __test__ = False

    async def map_test_impact(
        self, request: TestImpactMappingRequest
    ) -> TestImpactMappingResult: ...
