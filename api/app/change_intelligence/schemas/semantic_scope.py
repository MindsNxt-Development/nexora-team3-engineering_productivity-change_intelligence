"""Phase 8.2/8.3 — additive semantic scope classifications for Module 6.

Independent of Module 5/6 lexical classifications. Does not feed risk scoring,
test prioritisation, or Module 12 decision inputs. Phase 8.3 may surface
evidence-backed readiness conditions/warnings only (never auto-blockers from
missing evidence).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.analysis import EvidenceCertainty
from app.change_intelligence.schemas.context import CanonicalContext
from app.change_intelligence.schemas.scope_evidence import ScopeEvidenceOrigin


class SemanticFulfilmentClassification(StrEnum):
    """Internal wire values (backward compatible) with user-facing mapping:

    - implements → In Scope — Implemented
    - modified → In Scope — Modified
    - related_supporting → Already Implemented
    - partially_implements → Partially Completed
    - not_implemented → Not Completed
    - unrelated → Out of Scope
    - insufficient_evidence / ambiguous → Insufficient Evidence
    """

    IMPLEMENTS = "implements"
    MODIFIED = "modified"
    PARTIALLY_IMPLEMENTS = "partially_implements"
    NOT_IMPLEMENTED = "not_implemented"
    RELATED_SUPPORTING = "related_supporting"
    UNRELATED = "unrelated"
    CONTRADICTS = "contradicts"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    AMBIGUOUS = "ambiguous"


class OverallSemanticScopeClassification(StrEnum):
    """Roll-up of requirement-level semantic assessments.

    Conservative: a single contradicted requirement prevents a positive roll-up.
    """

    FULLY_ADDRESSED = "fully_addressed"
    PARTIALLY_ADDRESSED = "partially_addressed"
    SUPPORTING_ONLY = "supporting_only"
    UNSUPPORTED = "unsupported"
    CONTRADICTED = "contradicted"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    AMBIGUOUS = "ambiguous"
    NOT_EVALUATED = "not_evaluated"


class SemanticEvidenceCitation(CanonicalContext):
    """Traceable excerpt or pointer used by a semantic assessment."""

    kind: str = Field(min_length=1)
    evidence_id: str | None = None
    reference: str = Field(min_length=1)
    origin: ScopeEvidenceOrigin
    excerpt: str | None = None
    path: str | None = None
    symbol_stable_key: str | None = None
    requirement_id: str | None = None
    detail: str | None = None


class RequirementSemanticAssessment(CanonicalContext):
    requirement_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    source_kind: str = Field(min_length=1)
    classification: SemanticFulfilmentClassification
    certainty: EvidenceCertainty
    explanation: str = Field(min_length=1)
    related_paths: list[str] = Field(default_factory=list)
    related_symbols: list[str] = Field(default_factory=list)
    supported_intents: list[str] = Field(default_factory=list)
    unsupported_intents: list[str] = Field(default_factory=list)
    dependency_finding_ids: list[str] = Field(default_factory=list)
    evidence: list[SemanticEvidenceCitation] = Field(default_factory=list)
    assessment_method: Literal["deterministic", "llm", "llm_coerced"] = "deterministic"
    # LLM proposal before explicit preexisting-policy resolution (LLM path only).
    original_classification: SemanticFulfilmentClassification | None = None
    # Why classification changed under preexisting policy; set only when coerced.
    resolution_reason: str | None = None
    direct_implementation: list[str] = Field(default_factory=list)
    supporting_functionality: list[str] = Field(default_factory=list)
    missing_functionality: list[str] = Field(default_factory=list)
    unrelated_changes: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    # Presentation / report contract (optional; filled by LLM path or recovery).
    requirement_origin: (
        Literal["explicit_acceptance_criterion", "inferred_from_task"] | None
    ) = None
    expected_behaviour: str | None = None
    actual_behaviour: str | None = None
    pr_contribution: list[str] = Field(default_factory=list)
    preexisting_behaviour: list[str] = Field(default_factory=list)
    # Alias of preexisting_behaviour for report wording ("already present before PR").
    already_present_before_pr: list[str] = Field(default_factory=list)


class SemanticScopeSummary(CanonicalContext):
    implemented_requirement_ids: list[str] = Field(default_factory=list)
    modified_requirement_ids: list[str] = Field(default_factory=list)
    partially_implemented_requirement_ids: list[str] = Field(default_factory=list)
    not_implemented_requirement_ids: list[str] = Field(default_factory=list)
    related_supporting_requirement_ids: list[str] = Field(default_factory=list)
    unrelated_requirement_ids: list[str] = Field(default_factory=list)
    contradicted_requirement_ids: list[str] = Field(default_factory=list)
    insufficient_evidence_requirement_ids: list[str] = Field(default_factory=list)
    ambiguous_requirement_ids: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)


class SemanticScopeAnalysis(CanonicalContext):
    """Additive Module 6 semantic scope result (Phase 8.2)."""

    schema_version: Literal["8.2"] = "8.2"
    overall_classification: OverallSemanticScopeClassification
    summary: SemanticScopeSummary
    requirements: list[RequirementSemanticAssessment] = Field(default_factory=list)
    evaluated_requirement_count: int = Field(ge=0, default=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
