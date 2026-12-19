"""Explicit semantic resolution for Phase 8.2 LLM assessments.

Applies the pre-existing-behaviour policy only. Does not validate candidates,
recover from baseline, retain deterministic priors, or compute overall roll-up.
Invoked from ``_finalize_llm_candidate`` in ``scope_validation_llm`` after the
assessment gate inspects the LLM proposal. Records original vs final
classification and never invents evidence references.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from app.change_intelligence.analysis.scope_assessment_gate import (
    _Claim,
    _RequirementResult,
    _baseline_covers_requirement_behaviour,
    _fulfilment_lacks_requirement_relevant_pr_contribution,
    _has_requirement_relevant_behavioural_delta,
    _has_requirement_relevant_pr_contribution,
    _is_test_coverage_requirement,
    _package_indicates_unreliable_baseline,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _catalogue_entry_is_preexisting_or_supporting,
    _item_is_confirmed_preexisting,
)
from app.change_intelligence.schemas.requirement_evidence import (
    RequirementEvidencePackage,
)
from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    SemanticFulfilmentClassification,
)


@dataclass(frozen=True)
class _AssessmentResolution:
    """Observable outcome of semantic resolution for one LLM assessment."""

    original_classification: str
    final_classification: str
    method: Literal["llm", "llm_coerced"]
    reason: str | None = None

    @property
    def changed(self) -> bool:
        return self.method == "llm_coerced"


def _passthrough_resolution(classification: str) -> _AssessmentResolution:
    return _AssessmentResolution(
        original_classification=classification,
        final_classification=classification,
        method="llm",
        reason=None,
    )


def _preexisting_or_supporting_refs(
    references: list[str], catalogue: dict[str, dict[str, Any]]
) -> list[str]:
    """Keep citations that can justify related_supporting without PR fulfilment proof.

    C4.1: shared novelty eligibility — confirmed pre_existing/unchanged or
    supporting_only. Kind shortcuts and ``unknown`` fall-throughs removed.
    """
    kept: list[str] = []
    for reference in references:
        entry = catalogue.get(reference)
        if _catalogue_entry_is_preexisting_or_supporting(entry):
            kept.append(reference)
    return kept


def _package_preexisting_refs(
    package: RequirementEvidencePackage | None,
    catalogue: dict[str, dict[str, Any]],
) -> list[str]:
    """Select package item IDs with confirmed preexisting novelty (C4.1)."""
    if package is None:
        return []
    return [
        item.evidence_id
        for item in package.items
        if item.evidence_id in catalogue and _item_is_confirmed_preexisting(item)
    ][:8]


def _resolve_preexisting_assessment(
    candidate: _RequirementResult,
    *,
    catalogue: dict[str, dict[str, Any]],
    requirement_statement: str,
    package: RequirementEvidencePackage | None,
) -> tuple[_RequirementResult, _AssessmentResolution]:
    """Observe pre-existing-behaviour policy without rewriting an accepted LLM label.

    Resolution may record a flag reason. It never changes the candidate
    classification.
    """
    _ = (catalogue, requirement_statement, package)
    return candidate, _passthrough_resolution(candidate.classification)
    original_classification = candidate.classification
    should_coerce = False
    reason = ""
    test_coverage = _is_test_coverage_requirement(requirement_statement)
    if candidate.classification in {
        "implements",
        "modified",
        "partially_implements",
    } and _fulfilment_lacks_requirement_relevant_pr_contribution(
        candidate,
        catalogue,
        requirement_statement=requirement_statement,
        package=package,
        test_coverage=test_coverage,
    ):
        should_coerce = True
        reason = (
            "Cited behaviour matches pre-existing baseline functionality; the PR "
            "evidence does not newly introduce requirement-relevant conditions "
            "(unrelated diffs on the same path are not treated as fulfilment)."
        )
    elif candidate.classification == "modified" and (
        _baseline_covers_requirement_behaviour(
            catalogue=catalogue,
            requirement_statement=requirement_statement,
            package=package,
            candidate=candidate,
        )
        and not _has_requirement_relevant_behavioural_delta(
            candidate,
            catalogue,
            requirement_statement=requirement_statement,
            package=package,
        )
    ):
        # Enclosing-function edits near unchanged validation must not become
        # "modified" when the requirement-relevant behaviour is baseline-identical.
        should_coerce = True
        reason = (
            "Requirement-relevant behaviour is present unchanged in baseline "
            "evidence; nearby PR edits in the same function do not establish a "
            "requirement-relevant behavioural modification."
        )
    elif candidate.classification == "not_implemented" and _baseline_covers_requirement_behaviour(
        catalogue=catalogue,
        requirement_statement=requirement_statement,
        package=package,
        candidate=candidate,
    ):
        # Baseline/unchanged helpers already show the behaviour; missing
        # changed-file proof must not be treated as absence of the feature.
        should_coerce = True
        reason = (
            "Baseline or unchanged helper evidence already shows the "
            "distinctive requirement behaviour; this is already implemented "
            "before the PR rather than missing from the PR."
        )
    elif (
        candidate.classification == "modified"
        and package is not None
        and not _package_indicates_unreliable_baseline(package)
        and not _baseline_covers_requirement_behaviour(
            catalogue=catalogue,
            requirement_statement=requirement_statement,
            package=package,
            candidate=candidate,
        )
        and (
            _has_requirement_relevant_pr_contribution(
                candidate,
                catalogue,
                requirement_statement=requirement_statement,
                package=package,
                test_coverage=test_coverage,
            )
            or _has_requirement_relevant_behavioural_delta(
                candidate,
                catalogue,
                requirement_statement=requirement_statement,
                package=package,
            )
        )
    ):
        # Existing function ≠ existing requirement behaviour. When the baseline
        # does not establish the requested behaviour and the PR introduces it,
        # the fulfilment classification is implements rather than modified.
        rewritten = candidate.model_copy(update={"classification": "implements"})
        return rewritten, _AssessmentResolution(
            original_classification=original_classification,
            final_classification="implements",
            method="llm_coerced",
            reason=(
                "Requested behaviour was absent from baseline evidence and is "
                "introduced by this PR; editing an existing function does not "
                "make the requirement already implemented or merely modified."
            ),
        )
    if not should_coerce:
        return candidate, _passthrough_resolution(original_classification)

    kept_refs = _preexisting_or_supporting_refs(candidate.evidence_refs, catalogue)
    if not kept_refs:
        kept_refs = _package_preexisting_refs(package, catalogue)
    if not kept_refs:
        # Do not invent evidence references; leave the LLM proposal unchanged.
        return candidate, _passthrough_resolution(original_classification)

    source_claims = list(candidate.direct_implementation) or list(
        candidate.supporting_functionality
    )
    rewritten_claims = [
        claim.model_copy(
            update={
                "evidence_refs": [
                    ref
                    for ref in (claim.evidence_refs or kept_refs)
                    if ref in kept_refs
                ]
                or kept_refs
            }
        )
        for claim in source_claims
    ] or [
        _Claim(
            description=(
                "Pre-existing baseline behaviour relates to the criterion "
                "without PR-introduced fulfilment."
            ),
            evidence_refs=kept_refs,
        )
    ]
    resolved = candidate.model_copy(
        update={
            "classification": "related_supporting",
            "evidence_refs": kept_refs,
            "direct_implementation": [],
            "supporting_functionality": rewritten_claims,
            "missing_functionality": [],
            "rationale": f"{reason} {candidate.rationale}"[:900],
        }
    )
    return resolved, _AssessmentResolution(
        original_classification=original_classification,
        final_classification="related_supporting",
        method="llm_coerced",
        reason=reason,
    )


def _coerce_preexisting_assessment(
    candidate: _RequirementResult,
    *,
    catalogue: dict[str, dict[str, Any]],
    requirement_statement: str,
    package: RequirementEvidencePackage | None,
) -> _RequirementResult:
    """Compatibility wrapper: resolve and return only the adjusted candidate."""
    resolved, _resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=requirement_statement,
        package=package,
    )
    return resolved


def _apply_assessment_resolution(
    assessment: RequirementSemanticAssessment,
    resolution: _AssessmentResolution,
) -> RequirementSemanticAssessment:
    """Stamp resolution observability onto a materialized assessment."""
    try:
        original = SemanticFulfilmentClassification(resolution.original_classification)
    except ValueError:
        original = assessment.classification
    updated = assessment.model_copy(
        update={
            "assessment_method": resolution.method,
            "original_classification": original,
            "resolution_reason": resolution.reason,
        }
    )
    if resolution.changed:
        from app.change_intelligence.analysis.scope_assessment_trace import append_override

        updated = append_override(
            updated,
            component="scope_assessment_resolution",
            from_label=resolution.original_classification,
            to_label=resolution.final_classification,
            reason=resolution.reason or "Preexisting-behaviour resolution changed the LLM label.",
            evidence_ids=[
                citation.evidence_id
                for citation in updated.evidence
                if citation.evidence_id
            ],
        )
    return updated
