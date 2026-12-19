"""Deterministic baseline recovery for Phase 8.2 scope fulfilment.

Recovers related_supporting (already implemented) from validated baseline /
pre-existing Phase-2 package evidence when the retained assessment is still
insufficient_evidence or ambiguous. Invoked only from
``_finalize_requirement_assessment`` — never awards implements, modified,
partially_implements, or not_implemented, and never overrides conclusive
accepted LLM outcomes. Does not call the LLM.

Phase C3/C4.1: eligibility uses confirmed pre_existing/unchanged novelty via
``_package_baseline_establishes_behaviour`` / ``_baseline_item_eligible``.
``unknown`` never proves preexisting behaviour. This module does not
recalculate or remap EvidenceNovelty.
"""

from __future__ import annotations

from app.change_intelligence.analysis.scope_assessment_gate import (
    _requirement_origin_for_source,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _package_baseline_establishes_behaviour,
    _package_catalogue,
)
from app.change_intelligence.schemas.analysis import (
    EvidenceCertainty,
)
from app.change_intelligence.schemas.requirement_evidence import (
    RequirementEvidencePackage,
)
from app.change_intelligence.analysis.scope_assessment_trace import append_override
from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    SemanticEvidenceCitation,
    SemanticFulfilmentClassification,
)


def _recover_related_supporting_from_baseline(
    assessment: RequirementSemanticAssessment,
    *,
    package: RequirementEvidencePackage | None,
) -> RequirementSemanticAssessment | None:
    """Deterministic recovery: complete baseline package → related_supporting.

    Never awards implements / partially_implements. Does not call the LLM.
    Unrelated rows are never recovered. Accepted LLM labels are never rewritten.
    """
    if package is None:
        return None
    # Accepted LLM labels are never rewritten. UNRELATED is never recovered.
    if assessment.assessment_method in {"llm", "llm_coerced"}:
        return None
    if assessment.classification not in {
        SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        SemanticFulfilmentClassification.AMBIGUOUS,
    }:
        return None
    covering = _package_baseline_establishes_behaviour(
        package,
        assessment.statement,
        expected_behaviour=assessment.expected_behaviour or "",
    )
    if not covering:
        # Incomplete retrieval without inspected behavioural proof stays
        # unknown. Do not rewrite the prior to related_supporting, unrelated,
        # or not_implemented.
        return None
    if not package.baseline_complete:
        return None

    catalogue = _package_catalogue(package)
    refs = [
        item.evidence_id
        for item in covering
        if item.evidence_id in catalogue
    ][:8]
    if not refs:
        return None

    supporting_claims = [
        (
            f"Pre-existing behaviour in "
            f"{catalogue[ref].get('symbol_name') or catalogue[ref]['path']}: "
            f"{(catalogue[ref].get('excerpt') or '')[:180].strip()}"
        )
        for ref in refs
    ]
    citations = [
        SemanticEvidenceCitation(
            kind=catalogue[item]["kind"],
            evidence_id=item,
            reference=catalogue[item]["reference"],
            origin=catalogue[item]["origin"],
            excerpt=catalogue[item]["excerpt"][:300],
            path=catalogue[item]["path"],
            requirement_id=assessment.requirement_id,
            symbol_stable_key=catalogue[item].get("symbol_stable_key"),
        )
        for item in refs
    ]
    related_paths = sorted({catalogue[item]["path"] for item in refs})
    explanation = (
        "Recovered as already implemented before this PR from validated "
        "baseline/pre-existing Phase-2 evidence after LLM assessment was "
        "unavailable or rejected. "
        "Baseline excerpts establish the distinctive expected behaviour "
        "without PR-introduced fulfilment. "
        "Evidence: " + ", ".join(refs)
    )
    origin = _requirement_origin_for_source(str(assessment.source_kind or ""))
    # Keep the incoming method when it was an accepted LLM label so the
    # recovery override stays visible. Deterministic priors stay deterministic.
    preserved_method = (
        assessment.assessment_method
        if assessment.assessment_method in {"llm", "llm_coerced"}
        else "deterministic"
    )
    recovered = assessment.model_copy(
        update={
            "classification": SemanticFulfilmentClassification.RELATED_SUPPORTING,
            "certainty": EvidenceCertainty.MEDIUM,
            "explanation": explanation,
            "related_paths": related_paths,
            "related_symbols": [],
            "supported_intents": [],
            "unsupported_intents": [],
            "dependency_finding_ids": [],
            "evidence": citations,
            "assessment_method": preserved_method,
            "original_classification": (
                assessment.original_classification or assessment.classification
            ),
            "resolution_reason": (
                assessment.resolution_reason
                or "scope_baseline_recovery rewrote the retained label to "
                "related_supporting from validated baseline evidence."
            ),
            "direct_implementation": [],
            "supporting_functionality": supporting_claims,
            "missing_functionality": [],
            "unrelated_changes": [],
            "missing_evidence": [],
            "limitations": [
                "Baseline recovery uses only validated pre-existing/unchanged "
                "Phase-2 package excerpts; filenames and lexical overlap alone "
                "are not treated as proof.",
                "Baseline evidence cannot prove PR-introduced fulfilment "
                "(implements / modified / partially_implements).",
            ],
            "requirement_origin": origin or assessment.requirement_origin,
            "expected_behaviour": assessment.expected_behaviour
            or assessment.statement,
            "actual_behaviour": "; ".join(supporting_claims)[:500],
            "pr_contribution": [],
            "preexisting_behaviour": supporting_claims,
            "already_present_before_pr": supporting_claims,
        }
    )
    return append_override(
        recovered,
        component="scope_baseline_recovery",
        from_label=assessment.classification,
        to_label=SemanticFulfilmentClassification.RELATED_SUPPORTING,
        reason=(
            "Baseline recovery rewrote the retained assessment to "
            "related_supporting from validated pre-existing package evidence."
        ),
        evidence_ids=refs,
    )
