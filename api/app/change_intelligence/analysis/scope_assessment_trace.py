"""Helpers that record the per-requirement scope decision trail.

These functions copy labels and overrides. They never change a classification.
"""

from __future__ import annotations

from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    ScopeAssessmentOverride,
    ScopeAssessmentTrace,
    SemanticFulfilmentClassification,
)


def label_value(value: SemanticFulfilmentClassification | str | None) -> str | None:
    if value is None:
        return None
    return getattr(value, "value", value)


def append_override(
    assessment: RequirementSemanticAssessment,
    *,
    component: str,
    from_label: SemanticFulfilmentClassification | str,
    to_label: SemanticFulfilmentClassification | str,
    reason: str,
    evidence_ids: list[str] | None = None,
) -> RequirementSemanticAssessment:
    """Attach one override to the assessment trace without changing the label."""
    from_value = label_value(from_label) or "unknown"
    to_value = label_value(to_label) or "unknown"
    if from_value == to_value:
        return assessment
    trace = assessment.assessment_trace or ScopeAssessmentTrace(
        requirement_id=assessment.requirement_id
    )
    override = ScopeAssessmentOverride(
        component=component,
        from_label=from_value,
        to_label=to_value,
        reason=reason,
        evidence_ids=list(evidence_ids or []),
    )
    updated = trace.model_copy(update={"overrides": [*trace.overrides, override]})
    return assessment.model_copy(update={"assessment_trace": updated})


def attach_trace(
    assessment: RequirementSemanticAssessment,
    *,
    prompt: str | None,
    raw_llm_reply: str | None,
    gate_decision: str | None,
    label_before_post_processing: str | None,
    extra_overrides: list[ScopeAssessmentOverride] | None = None,
    parser_notes: list[str] | None = None,
) -> RequirementSemanticAssessment:
    """Stamp the final trail onto an assessment after post-processing."""
    existing = assessment.assessment_trace
    overrides = list(existing.overrides) if existing is not None else []
    if extra_overrides:
        overrides.extend(extra_overrides)
    # Keep overrides already recorded by resolution/recovery/refinement.
    seen: set[tuple[str, str, str, str]] = set()
    unique: list[ScopeAssessmentOverride] = []
    for item in overrides:
        key = (item.component, item.from_label, item.to_label, item.reason)
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    trace = ScopeAssessmentTrace(
        requirement_id=assessment.requirement_id,
        prompt=prompt if prompt is not None else (None if existing is None else existing.prompt),
        raw_llm_reply=(
            raw_llm_reply
            if raw_llm_reply is not None
            else (None if existing is None else existing.raw_llm_reply)
        ),
        gate_decision=(
            gate_decision
            if gate_decision is not None
            else (None if existing is None else existing.gate_decision)
        ),
        label_before_post_processing=(
            label_before_post_processing
            if label_before_post_processing is not None
            else (
                None
                if existing is None
                else existing.label_before_post_processing
            )
        ),
        overrides=unique,
        final_label=label_value(assessment.classification),
        parser_notes=list(
            parser_notes
            if parser_notes is not None
            else ([] if existing is None else existing.parser_notes)
        ),
        judge_model=(
            None if existing is None else existing.judge_model
        ),
    )
    return assessment.model_copy(update={"assessment_trace": trace})
