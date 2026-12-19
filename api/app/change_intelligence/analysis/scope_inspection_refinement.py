"""Inspection-aware refinement for leftover insufficient scope assessments.

Runs only after LLM/prior selection and baseline recovery. Never awards
implements, modified, or related_supporting. Never treats incomplete baseline
inspection as proof of absence or as an automatic Out of Scope result.
"""

from __future__ import annotations

from app.change_intelligence.analysis.scope_assessment_utils import (
    _coverage_body_terms,
    _item_contributes_behaviour,
    _matched_distinctive_terms,
    _package_baseline_establishes_behaviour,
    _package_catalogue,
    _requirement_distinctive_terms,
)
from app.change_intelligence.schemas.analysis import EvidenceCertainty
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    RequirementEvidencePackage,
    RetrievedEvidenceItem,
)
from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    SemanticEvidenceCitation,
    SemanticFulfilmentClassification,
)
from app.change_intelligence.schemas.scope_evidence import ScopeEvidenceOrigin


_UNPROVEN = {
    SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
    SemanticFulfilmentClassification.AMBIGUOUS,
}


def refine_assessment_after_inspection(
    assessment: RequirementSemanticAssessment,
    *,
    package: RequirementEvidencePackage | None,
) -> RequirementSemanticAssessment:
    """Flag inspection gaps. Never rewrite an accepted LLM label."""
    if package is None:
        return assessment
    # Post-processing is flag-only. Labels are not rewritten after the judge
    # or the deterministic prior.
    notes = list(assessment.limitations or [])
    if package.baseline_candidate_inspection_complete is False:
        notes.append(
            "Relevant baseline behaviour has not been fully inspected."
        )
    if package.pr_change_inspection_complete is False:
        notes.append("Pull-request changes were not fully inspected.")
    if notes == list(assessment.limitations or []):
        return assessment
    return assessment.model_copy(
        update={"limitations": list(dict.fromkeys(notes))}
    )

    covering = _package_baseline_establishes_behaviour(
        package,
        assessment.statement,
        expected_behaviour=assessment.expected_behaviour or "",
    )
    inspection_observed = (
        package.pr_change_inspection_complete is not None
        and package.baseline_candidate_inspection_complete is not None
    )

    if assessment.classification == SemanticFulfilmentClassification.UNRELATED:
        if covering:
            # Covering baseline proof outranks an unrelated PR-diff reading.
            # Recovery itself only rewrites unproven rows; leave conclusive
            # related_supporting / implements outcomes untouched elsewhere.
            return assessment
        if (
            inspection_observed
            and package.baseline_candidate_inspection_complete is False
            and package.pr_change_inspection_complete is not True
        ):
            return _as_insufficient(
                assessment,
                explanation=(
                    "Relevant baseline behaviour has not been fully inspected, "
                    "so the pull-request changes cannot be classified as unrelated."
                ),
                missing=[
                    "Relevant baseline behaviour has not been fully inspected."
                ],
            )
        if (
            inspection_observed
            and package.baseline_candidate_inspection_complete is False
        ):
            return _with_missing_notes(assessment, package)
        return assessment

    if assessment.classification not in _UNPROVEN:
        return assessment

    if covering:
        return _with_missing_notes(assessment, package)

    if not inspection_observed:
        return _with_missing_notes(assessment, package)

    if package.pr_change_inspection_complete is not True:
        return _as_insufficient(
            assessment,
            explanation=assessment.explanation,
            missing=["Pull-request changes were not fully inspected."],
        )

    if package.baseline_candidate_inspection_complete is not True:
        return _as_insufficient(
            assessment,
            explanation=(
                "Relevant baseline behaviour has not been fully inspected. "
                "Missing baseline evidence is not proof that the behaviour is absent."
            ),
            missing=["Relevant baseline behaviour has not been fully inspected."],
        )

    if _pr_changes_behaviourally_relate(package, assessment.statement):
        return _as_insufficient(
            assessment,
            explanation=assessment.explanation,
            missing=[
                "Inspected pull-request changes relate to this requirement, "
                "but the available proof is incomplete."
            ],
        )

    return _as_unrelated(assessment, package)


def _pr_changes_behaviourally_relate(
    package: RequirementEvidencePackage,
    statement: str,
) -> bool:
    """True when inspected PR-change excerpts contribute the requested behaviour.

    Shared vocabulary, a matching path, or a single distinctive token is not
    enough to treat a pull-request change as related.
    """
    distinctive = _requirement_distinctive_terms(statement, package=package)
    for item in package.items:
        if not _is_pr_change_item(item):
            continue
        if _item_contributes_behaviour(
            item, statement=statement, distinctive=distinctive
        ):
            return True
        body_terms = _coverage_body_terms(
            item.excerpt or "", symbol_name=item.symbol_name
        )
        matched = _matched_distinctive_terms(distinctive, body_terms)
        if len(distinctive) > 1 and len(matched) >= 2:
            return True
    return False


def _is_pr_change_item(item: RetrievedEvidenceItem) -> bool:
    if item.kind == EvidenceItemKind.DIFF:
        return True
    return item.novelty == EvidenceNovelty.INTRODUCED_BY_PR and item.kind in {
        EvidenceItemKind.HEAD_SOURCE,
        EvidenceItemKind.TEST,
        EvidenceItemKind.CHANGED_SYMBOL,
    }


def _as_insufficient(
    assessment: RequirementSemanticAssessment,
    *,
    explanation: str,
    missing: list[str],
) -> RequirementSemanticAssessment:
    notes = list(dict.fromkeys([*(assessment.missing_evidence or []), *missing]))
    return assessment.model_copy(
        update={
            "classification": SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
            "certainty": EvidenceCertainty.LOW,
            "explanation": explanation or assessment.explanation,
            "missing_evidence": notes,
        }
    )


def _with_missing_notes(
    assessment: RequirementSemanticAssessment,
    package: RequirementEvidencePackage,
) -> RequirementSemanticAssessment:
    missing = list(assessment.missing_evidence or [])
    if package.baseline_candidate_inspection_complete is False:
        missing.append("Relevant baseline behaviour has not been fully inspected.")
    if package.pr_change_inspection_complete is False:
        missing.append("Pull-request changes were not fully inspected.")
    if missing == list(assessment.missing_evidence or []):
        return assessment
    return assessment.model_copy(
        update={"missing_evidence": list(dict.fromkeys(missing))}
    )


def _as_unrelated(
    assessment: RequirementSemanticAssessment,
    package: RequirementEvidencePackage,
) -> RequirementSemanticAssessment:
    catalogue = _package_catalogue(package)
    citations: list[SemanticEvidenceCitation] = []
    unrelated_changes: list[str] = []
    for item in package.items:
        if not _is_pr_change_item(item):
            continue
        entry = catalogue.get(item.evidence_id)
        if entry is None:
            continue
        citations.append(
            SemanticEvidenceCitation(
                kind=entry["kind"],
                evidence_id=item.evidence_id,
                reference=entry["reference"],
                origin=entry.get("origin") or ScopeEvidenceOrigin.DIRECT,
                excerpt=(entry.get("excerpt") or "")[:300],
                path=entry.get("path"),
                requirement_id=assessment.requirement_id,
                symbol_stable_key=entry.get("symbol_stable_key"),
            )
        )
        unrelated_changes.append(
            f"Inspected pull-request change in {item.path} does not implement "
            "this requirement."
        )
        if len(citations) >= 4:
            break
    if not citations:
        return _as_insufficient(
            assessment,
            explanation=assessment.explanation,
            missing=["Inspectable pull-request diffs were not available."],
        )
    return assessment.model_copy(
        update={
            "classification": SemanticFulfilmentClassification.UNRELATED,
            "certainty": EvidenceCertainty.MEDIUM,
            "explanation": (
                "Inspected pull-request changes do not implement this requirement, "
                "and inspected baseline excerpts do not establish the requested "
                "behaviour."
            ),
            "related_paths": [],
            "supported_intents": [],
            "unsupported_intents": [assessment.statement],
            "direct_implementation": [],
            "supporting_functionality": [],
            "missing_functionality": [],
            "unrelated_changes": unrelated_changes,
            "missing_evidence": [],
            "evidence": citations,
            "pr_contribution": [],
            "preexisting_behaviour": [],
            "already_present_before_pr": [],
            "assessment_method": "deterministic",
        }
    )
