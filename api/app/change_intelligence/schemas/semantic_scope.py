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

    - implements → In Scope — Implemented (PR introduces requested behaviour
      that baseline evidence does not already establish)
    - modified → In Scope — Modified (requested behaviour already existed and
      the PR materially changed that same behaviour)
    - related_supporting → Already Implemented
    - partially_implements → Partially Completed
    - not_implemented → Not Completed
    - unrelated → Out of Scope
    - insufficient_evidence / ambiguous → Insufficient Evidence
    - needs_review → Needs review: fulfilment judges disagreed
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
    NEEDS_REVIEW = "needs_review"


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


class ScopeAssessmentOverride(CanonicalContext):
    """One post-processing rewrite of an accepted or retained label."""

    component: str = Field(min_length=1)
    from_label: str = Field(min_length=1)
    to_label: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    evidence_ids: list[str] = Field(default_factory=list)


class ScopeAssessmentTrace(CanonicalContext):
    """Per-requirement decision trail persisted with the analysis snapshot."""

    requirement_id: str = Field(min_length=1)
    prompt: str | None = None
    raw_llm_reply: str | None = None
    gate_decision: str | None = None
    label_before_post_processing: str | None = None
    overrides: list[ScopeAssessmentOverride] = Field(default_factory=list)
    final_label: str | None = None
    parser_notes: list[str] = Field(default_factory=list)
    judge_model: str | None = None
    # Final label of each fulfilment judge run, in run order.
    fulfilment_votes: list[str] = Field(default_factory=list)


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
    # Informational judge remarks that never block delivery (e.g. "not covered by a test").
    fulfilment_notes: list[str] = Field(default_factory=list)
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
    # Observability: prompt, raw LLM reply, gate, pre-post-processing label,
    # overrides, and final label. Absent on older snapshots.
    assessment_trace: ScopeAssessmentTrace | None = None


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


class ScopeDecisionRecord(CanonicalContext):
    """Single published scope decision. Fulfilment never feeds scope_verdict."""

    scope_verdict: Literal[
        "in_scope",
        "partially_in_scope",
        "out_of_scope",
        "insufficient_evidence",
    ] | None = None
    analysis_status: Literal["ok", "analysis_failed"] = "ok"
    analysis_failure_reason: str | None = None
    # Safe provider facts: HTTP status, error type/code, Retry-After, rate-limit headers.
    analysis_failure_diagnostics: dict[str, object] | None = None
    fulfilment_summary: dict[str, str] = Field(default_factory=dict)
    confidence: Literal["high", "medium", "low"] = "low"
    overrides: list[ScopeAssessmentOverride] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    hunk_attributions: list[dict[str, object]] = Field(default_factory=list)
    file_labels: dict[str, str] = Field(default_factory=dict)
    judge_model: str | None = None
    attribution_prompt: str | None = None
    attribution_raw_reply: str | None = None
    attribution_normalisations: list[dict[str, str]] = Field(default_factory=list)
    # Attribution judge runs voted on per hunk, and the non-test hunks they disagreed on.
    attribution_votes: int | None = None
    attribution_variations: list[dict[str, object]] = Field(default_factory=list)
    # Each rejected attribution reply: vote, attempt, model, chunk, rule, hunk_id, detail, reason.
    attribution_rejections: list[dict[str, object]] = Field(default_factory=list)
    # Each attribution call: vote, hunks in the chunk, prompt chars, outcome
    # (judged/partially_judged/rejected/provider_error).
    attribution_calls: list[dict[str, object]] = Field(default_factory=list)
    # Each switch to JUDGE_FALLBACK_MODEL: stage, fallback_from, fallback_to, reason.
    judge_fallbacks: list[dict[str, object]] = Field(default_factory=list)
    # Other board tasks this pull request affects. Absent on older snapshots.
    # Each record is task-level: impact_type, severity for conflict_risk,
    # a one-line reason, and evidence as file/symbol/line. An
    # implements_other_task record also carries delivery fully or partially
    # and, when partial, a one-line missing summary.
    # A supports-only hunk that implements another task is relabelled unrelated
    # and the scope verdict is recomputed, lower only.
    cross_task_impacts: list[dict[str, object]] = Field(default_factory=list)
    cross_task_notes: list[str] = Field(default_factory=list)


class SemanticScopeAnalysis(CanonicalContext):
    """Additive Module 6 semantic scope result (Phase 8.2)."""

    schema_version: Literal["8.2"] = "8.2"
    overall_classification: OverallSemanticScopeClassification
    summary: SemanticScopeSummary
    requirements: list[RequirementSemanticAssessment] = Field(default_factory=list)
    evaluated_requirement_count: int = Field(ge=0, default=0)
    limitations: list[str] = Field(default_factory=list)
    explanation: str = Field(min_length=1)
    scope_decision: ScopeDecisionRecord | None = None
