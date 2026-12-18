"""Evidence-grounded Phase 8.2 requirement fulfilment using the existing spine.

Authoritative assessment ownership (Phase B2)
---------------------------------------------
Each requirement receives exactly one final classification through
``_finalize_requirement_assessment`` after optional LLM judgement:

1. LLM proposal (judge) — raw candidate only; does not finalize.
2. Gate (``_candidate_rejection_category``) — validates structure/identity/evidence;
   never rewrites classifications; rejects ``not_implemented`` and
   ``partially_implements`` with ``missing_functionality`` under incomplete
   retrieval/baseline (C5.2 / C5.2.2 — no partial-to-full promotion).
3. Resolution (``_resolve_preexisting_assessment``) — existing preexisting-behaviour
   policy only; records observability (``llm`` / ``llm_coerced``).
4. Re-gate — resolved forms cannot bypass validation.
5. Materialize (``_to_assessment`` + ``_apply_assessment_resolution``) — once per
   accepted LLM candidate via ``_finalize_llm_candidate``.
6. Baseline recovery — only when the retained assessment is still
   ``insufficient_evidence`` or ``ambiguous``; only ``related_supporting``.
7. Deterministic prior — retained only when no accepted LLM assessment exists;
   never overrides a valid accepted LLM assessment.
8. Roll-up (``package_semantic_scope_assessments``) — overall status only; does not
   mutate per-requirement classifications.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.change_intelligence.analysis.scope_json import (
    _AssessmentRejection,
    _extract_assessments_payload,
    _first_json_value_span,
    _json_object,
    _normalize_assessment_item,
    _normalize_claim_list,
    _normalize_interpretation,
    _normalize_json_candidate,
    _parse_provider_json_object,
    _strip_provider_noise,
    _trailing_json_value_start,
    _truncate_text,
)
from app.change_intelligence.analysis.scope_llm_judge import (
    _MAX_PROMPT_CHARS,
    _RETRIEVAL_STOPWORDS,
    _SYSTEM_PROMPT,
    _assertion_role,
    _canonical_package_novelty,
    _catalogue_entry_from_package_item,
    _catalogue_entry_is_preexisting_or_supporting,
    _catalogue_id,
    _coverage_context,
    _evidence_catalogue,
    _item_fulfilment_capable,
    _item_is_confirmed_preexisting,
    _novelty_is_confirmed_preexisting,
    _package_catalogue,
    _package_prompt,
    _package_requirement_batches,
    _package_selection_notes,
    _relevant_excerpt,
    _render_excerpt_lines,
    _requirement_batches,
    _requirement_prompt,
    _retrieval_terms,
    _run_package_judgement_batches,
    _user_prompt,
)

from app.change_intelligence.analysis.scope_baseline_recovery import (
    _recover_related_supporting_from_baseline,
)
from app.change_intelligence.analysis.scope_assessment_resolution import (
    _AssessmentResolution,
    _apply_assessment_resolution,
    _coerce_preexisting_assessment,
    _package_preexisting_refs,
    _passthrough_resolution,
    _preexisting_or_supporting_refs,
    _resolve_preexisting_assessment,
)
from app.change_intelligence.analysis.scope_assessment_gate import (
    _ABSENCE_CLAIM_MARKERS,
    _BASELINE_BEHAVIOUR_MARKERS,
    _Claim,
    _DECISION_FRAGMENT_RE,
    _GENERIC_REQUIREMENT_TERMS,
    _RESTORE_CAPACITY_TERMS,
    _RETURN_BEHAVIOUR_TERMS,
    _RequirementInterpretation,
    _RequirementResult,
    _STATE_RESTORATION_MARKERS,
    _STRUCTURAL_BEHAVIOUR_TOKENS,
    _absence_claim_contradicted_by_citations,
    _assessment_equivalence_key,
    _baseline_covers_requirement_behaviour,
    _baseline_item_eligible,
    _baseline_signal_blob,
    _behaviour_signal_tokens,
    _candidate_rejection_category,
    _canonicalize_candidate_evidence_refs,
    _canonicalize_ref_list,
    _catalogue_item_is_pr_fulfilment,
    _claim_grounded_in_citations,
    _collapse_raw_assessment_duplicates,
    _covering_baseline_items,
    _decision_fragments,
    _distinctive_terms_covered,
    _evidence_behaviour_signals,
    _excerpt_shows_return_state_restoration,
    _fulfilment_lacks_requirement_relevant_pr_contribution,
    _has_assertion_backed_test,
    _has_fulfilment_capable_citation,
    _has_inspectable_changed_evidence,
    _has_matching_test_subject,
    _has_non_test_implementation,
    _has_pr_implementation_proof,
    _has_pre_existing_or_supporting_citation,
    _has_requirement_relevant_behavioural_delta,
    _has_requirement_relevant_pr_contribution,
    _implements_only_from_preexisting_behaviour,
    _is_test_coverage_requirement,
    _is_test_path,
    _log_assessment_rejection,
    _map_evidence_ref,
    _omission_blocks_baseline_items,
    _package_baseline_establishes_behaviour,
    _package_retrieval_incomplete,
    _requirement_behaviour_signals,
    _requirement_distinctive_terms,
    _requirement_origin_for_source,
    _safe_requirement_id,
    _schema_validation_detail,
    _signals_relate,
    _to_assessment,
    _unambiguous_package_ref_aliases,
    _unsupported_paths,
    _valid_candidate,
)
from app.change_intelligence.analysis.semantic_scope import (
    package_semantic_scope_assessments,
)
from app.change_intelligence.schemas.analysis import (
    EvidenceCertainty,
    FileChangeAnalysis,
    RequirementKind,
)
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    TaskScopeComparisonResult,
)
from app.change_intelligence.schemas.requirement_evidence import (
    RequirementEvidencePackage,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeEvidenceOrigin,
    ScopeEvidenceSpine,
)
from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    SemanticFulfilmentClassification,
)
from app.llm.errors import LLMError, LLMNotConfiguredError, LLMTimeoutError
from app.llm.models import LLMCompletionRequest, LLMMessage
from app.llm.service import LLMService

logger = logging.getLogger(__name__)

_MAX_RELATIONS = 4
_MIN_REQUIREMENT = 12
_MIN_EVIDENCE = 8


class _Relation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    path: str = Field(min_length=1)
    requirement_id: str = Field(min_length=1)
    requirement_excerpt: str = Field(min_length=_MIN_REQUIREMENT, max_length=300)
    evidence_excerpt: str = Field(min_length=_MIN_EVIDENCE, max_length=300)
    explanation: str = Field(min_length=1, max_length=500)


async def explain_scope_comparison(
    result: TaskScopeComparisonResult,
    llm: LLMService | None,
) -> TaskScopeComparisonResult:
    """Add the legacy grounded relation explanation without changing classifications."""
    return await _run_scope_llm(
        result, llm, apply_assessments=False, explain_relations=True
    )


async def assess_scope_fulfilment(
    result: TaskScopeComparisonResult,
    llm: LLMService | None,
) -> TaskScopeComparisonResult:
    """Apply evidence-validated fulfilment to Phase 8.2 only, preserving legacy fields."""
    return await _assess_scope_fulfilment_batched(result, llm)


async def _run_scope_llm(
    result: TaskScopeComparisonResult,
    llm: LLMService | None,
    *,
    apply_assessments: bool,
    explain_relations: bool,
) -> TaskScopeComparisonResult:
    """Share one bounded request/validator across Phase 8.2 and legacy narration."""
    if llm is None or result.availability != ScopeComparisonAvailability.AVAILABLE:
        return result
    spine = result.evidence_spine
    semantic = result.semantic_scope
    if spine is None or semantic is None or not semantic.requirements:
        return result

    catalogue = _evidence_catalogue(spine)
    links = _links(result)
    has_diff = any(item["kind"] == "diff" for item in catalogue.values())
    if not has_diff and not (explain_relations and links):
        if apply_assessments:
            return _semantic_limitation(
                result,
                "LLM requirement assessment was not applied because no changed diff "
                "excerpts were available; deterministic assessments were retained.",
            )
        return result
    prompt = _user_prompt(spine, semantic.requirements, catalogue)
    if len(prompt) > _MAX_PROMPT_CHARS:
        if apply_assessments:
            return _semantic_limitation(
                result,
                "LLM requirement assessment was not applied because the evidence "
                "exceeded the bounded prompt size; deterministic assessments were retained.",
            )
        return _limitation(
            result,
            "LLM requirement assessment was not applied because the evidence exceeded "
            "the bounded prompt size.",
        )

    try:
        completion = await llm.complete(
            LLMCompletionRequest(
                messages=(
                    LLMMessage(role="system", content=_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=prompt),
                ),
                temperature=0,
                max_tokens=5000,
                disable_thinking=True,
            )
        )
    except LLMNotConfiguredError:
        return result
    except LLMTimeoutError:
        if apply_assessments:
            return _semantic_limitation(
                result,
                "LLM requirement assessment was not applied because the request timed "
                "out; deterministic assessments were retained.",
            )
        return _limitation(
            result,
            "LLM requirement assessment was not applied because the request timed out.",
        )
    except LLMError:
        if apply_assessments:
            return _semantic_limitation(
                result,
                "LLM requirement assessment was not applied because the request failed; "
                "deterministic assessments were retained.",
            )
        return _limitation(
            result,
            "LLM requirement assessment was not applied because the request failed.",
        )
    except Exception:  # noqa: BLE001 — optional model failures must not fail scope analysis
        if apply_assessments:
            return _semantic_limitation(
                result,
                "LLM requirement assessment was not applied because the provider "
                "returned an unexpected error; deterministic assessments were retained.",
            )
        return _limitation(
            result,
            "LLM requirement assessment was not applied because the provider returned "
            "an unexpected error.",
        )

    payload, parse_rejection = _parse_provider_json_object(
        completion.content,
        requirement_id=None,
        finish_reason=getattr(completion, "finish_reason", None),
    )
    if payload is None:
        if parse_rejection is not None:
            _log_assessment_rejection(parse_rejection)
        if apply_assessments:
            note = (
                "LLM requirement assessment was not applied because the response was "
                "not valid JSON; deterministic assessments were retained."
            )
            if parse_rejection is not None:
                detail = (parse_rejection.detail or "").strip()
                note = (
                    f"{note} Parse stage={parse_rejection.stage} "
                    f"category={parse_rejection.category}"
                    + (f" detail={detail}." if detail else ".")
                )
            return _semantic_limitation(result, note)
        return _limitation(
            result,
            "LLM requirement assessment was not applied because the response was not valid JSON.",
        )

    updated = result
    raw_assessments = _extract_assessments_payload(payload)
    if apply_assessments and raw_assessments is not None:
        by_id, rejections = _accepted_assessments(
            raw_assessments, semantic.requirements, catalogue
        )
        rejected = len(rejections)
        packages_by_id = {
            package.requirement_id: package
            for package in spine.requirement_evidence_packages or []
        }
        if by_id or rejected:
            # Same authority as the batched path: LLM accept | prior → recovery → roll-up.
            assessments = [
                _finalize_requirement_assessment(
                    item,
                    llm_assessment=by_id.get(item.requirement_id),
                    package=packages_by_id.get(item.requirement_id),
                )[0]
                for item in semantic.requirements
            ]
            limitations = list(semantic.limitations)
            if by_id:
                limitations.append(
                    "LLM requirement fulfilment was applied only where each cited evidence "
                    "reference matched the supplied repository or diff evidence."
                )
            if rejected:
                limitations.append(
                    f"{rejected} LLM requirement assessment(s) were rejected because "
                    "their evidence references or structure were unsupported."
                )
                if not by_id:
                    limitations.append(
                        "Deterministic assessments were retained where no LLM "
                        "assessment was accepted."
                    )
                limitations.extend(_format_rejection_summaries(rejections))
            updated_semantic = package_semantic_scope_assessments(
                assessments, limitations
            )
            updated = updated.model_copy(update={"semantic_scope": updated_semantic})
    elif apply_assessments:
        updated = _semantic_limitation(
            updated,
            "LLM response omitted requirement assessments; deterministic assessments "
            "were retained.",
        )

    if not explain_relations:
        return updated
    accepted, rejected_relations = _accepted(payload.get("relations"), links)
    if accepted:
        updated = updated.model_copy(
            update={"explanation": f"{updated.explanation} {' '.join(accepted)}"}
        )
    if rejected_relations:
        updated = _limitation(
            updated,
            "Some LLM scope statements were omitted because they were not supported "
            "by the linked requirement and changed-file evidence.",
        )
    return updated


async def _assess_scope_fulfilment_batched(
    result: TaskScopeComparisonResult,
    llm: LLMService | None,
) -> TaskScopeComparisonResult:
    """Assess each requirement against its Phase-2 evidence package."""
    if result.availability != ScopeComparisonAvailability.AVAILABLE:
        return result
    spine = result.evidence_spine
    semantic = result.semantic_scope
    if spine is None or semantic is None or not semantic.requirements:
        return result

    packages_by_id = {
        package.requirement_id: package
        for package in spine.requirement_evidence_packages or []
    }
    if not packages_by_id:
        if llm is None:
            return result
        return _semantic_limitation(
            result,
            "LLM requirement assessment was not applied because no Phase-2 "
            "requirement evidence packages were available; deterministic "
            "assessments were retained.",
        )

    # Deterministic priors from classify_semantic_scope; never written again except
    # through _finalize_requirement_assessment below.
    priors_by_id = {item.requirement_id: item for item in semantic.requirements}
    llm_accepted: dict[str, RequirementSemanticAssessment] = {}
    accepted_count = rejected_count = 0
    failure_notes: list[str] = []
    all_rejections: list[_AssessmentRejection] = []
    oversized: list[str] = []

    if llm is not None:
        batch_results, oversized, judge_failure_notes = await _run_package_judgement_batches(
            spine, semantic.requirements, packages_by_id, llm
        )
        failure_notes.extend(judge_failure_notes)
        for batch in batch_results:
            requirements = batch.requirements
            selected = batch.selected
            evidence_by_requirement = batch.evidence_by_requirement
            selection_notes = batch.selection_notes
            if batch.raw_assessments is None:
                for parse_rejection in batch.parse_rejections:
                    # Preserve prior logging: synthetic fallback (parser returned
                    # no rejection) was appended without a log line.
                    if parse_rejection.detail != "provider response was not valid JSON":
                        _log_assessment_rejection(parse_rejection)
                    all_rejections.append(parse_rejection)
                if batch.failure_note:
                    failure_notes.append(batch.failure_note)
                continue
            packages_for_batch = {
                item.requirement_id: packages_by_id[item.requirement_id]
                for item in requirements
                if item.requirement_id in packages_by_id
            }
            accepted, rejections = _accepted_assessments(
                batch.raw_assessments,
                requirements,
                selected,
                evidence_by_requirement=evidence_by_requirement,
                selection_notes_by_requirement=selection_notes,
                packages_by_id=packages_for_batch,
            )
            accepted_count += len(accepted)
            rejected_count += len(rejections)
            all_rejections.extend(rejections)
            llm_accepted.update(accepted)

    # Single authority: one final assessment per requirement (LLM | prior → recovery).
    assessments_by_id: dict[str, RequirementSemanticAssessment] = {}
    recovered_count = 0
    for requirement_id, prior in priors_by_id.items():
        finalized, recovered = _finalize_requirement_assessment(
            prior,
            llm_assessment=llm_accepted.get(requirement_id),
            package=packages_by_id.get(requirement_id),
        )
        assessments_by_id[requirement_id] = finalized
        if recovered:
            recovered_count += 1

    still_insufficient = sum(
        1
        for item in assessments_by_id.values()
        if item.classification
        == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    )
    llm_attempted = bool(
        accepted_count or rejected_count or failure_notes or oversized
    )
    if not (
        accepted_count
        or rejected_count
        or recovered_count
        or oversized
        or failure_notes
    ):
        return result

    limitations = list(semantic.limitations)
    if accepted_count:
        limitations.append(
            f"Phase 8.2 accepted {accepted_count} LLM requirement assessment(s); "
            "citations were validated against each requirement's Phase-2 evidence package."
        )
    parse_rejections = [
        item for item in all_rejections if item.stage == "json_parse"
    ]
    assessment_rejections = [
        item for item in all_rejections if item.stage != "json_parse"
    ]
    if rejected_count:
        limitations.append(
            f"Phase 8.2 rejected {rejected_count} LLM requirement assessment(s) "
            "because their structure or evidence references were unsupported."
        )
        limitations.extend(_format_rejection_summaries(assessment_rejections))
    if parse_rejections:
        limitations.append(
            f"Phase 8.2 JSON parse failure for {len(parse_rejections)} "
            "requirement batch(es); affected batches retained deterministic "
            "assessments."
        )
        limitations.extend(_format_rejection_summaries(parse_rejections))
    if recovered_count:
        limitations.append(
            f"Phase 8.2 recovered {recovered_count} requirement(s) as "
            "related_supporting from validated baseline/pre-existing package "
            "evidence after LLM rejection or deterministic insufficient_evidence."
        )
    if llm_attempted and still_insufficient:
        limitations.append(
            f"Phase 8.2 retained deterministic fallback for {still_insufficient} "
            "requirement(s) without an accepted LLM assessment or baseline recovery."
        )
    if oversized:
        limitations.append(
            "Some requirement packages exceeded the configured prompt limit and "
            "were not sent to the model."
        )
    limitations.extend(failure_notes)
    updated_semantic = package_semantic_scope_assessments(
        list(assessments_by_id.values()), limitations
    )
    return result.model_copy(update={"semantic_scope": updated_semantic})


def _format_rejection_summaries(rejections: list[_AssessmentRejection]) -> list[str]:
    """Compact, non-sensitive rejection lines for semantic limitations / diagnostics."""
    if not rejections:
        return []
    by_key: dict[tuple[str | None, str, str, str], int] = {}
    for item in rejections:
        # Keep schema field paths / parse diagnostics; never include raw provider text.
        detail = (item.detail or "").strip()[:240]
        key = (item.requirement_id, item.stage, item.category, detail)
        by_key[key] = by_key.get(key, 0) + 1
    lines: list[str] = []
    for (requirement_id, stage, category, detail), count in sorted(
        by_key.items(),
        key=lambda entry: (
            entry[0][0] or "",
            entry[0][1],
            entry[0][2],
            entry[0][3],
        ),
    ):
        target = requirement_id or "unknown"
        suffix = f" (x{count})" if count > 1 else ""
        detail_part = f" detail={detail}" if detail else ""
        lines.append(
            f"LLM assessment rejected for {target}: stage={stage} "
            f"category={category}{detail_part}{suffix}."
        )
    return lines


def _finalize_llm_candidate(
    candidate: _RequirementResult,
    *,
    requirement: RequirementSemanticAssessment,
    catalogue: dict[str, dict[str, Any]],
    allowed_refs: set[str] | None,
    selection_notes: list[str],
    package: RequirementEvidencePackage | None,
) -> tuple[RequirementSemanticAssessment | None, _AssessmentRejection | None]:
    """Gate → resolve → re-gate → materialize one LLM candidate.

    Returns ``(assessment, None)`` when accepted, or ``(None, rejection)`` when
    the proposal (and any eligible resolved form) cannot be validated.
    """
    statement = requirement.statement
    candidate = _canonicalize_candidate_evidence_refs(candidate, catalogue)
    reject_category = _candidate_rejection_category(
        candidate,
        catalogue,
        allowed_refs=allowed_refs,
        selection_notes=selection_notes,
        requirement_statement=statement,
        package=package,
    )
    resolved_candidate, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=statement,
        package=package,
    )
    if reject_category is None:
        if resolution.changed:
            re_reject = _candidate_rejection_category(
                resolved_candidate,
                catalogue,
                allowed_refs=allowed_refs,
                selection_notes=selection_notes,
                requirement_statement=statement,
                package=package,
            )
            if re_reject is not None:
                # Keep the gate-accepted LLM proposal rather than accept an
                # invalid policy-adjusted form.
                resolved_candidate = candidate
                resolution = _passthrough_resolution(candidate.classification)
    elif resolution.changed:
        re_reject = _candidate_rejection_category(
            resolved_candidate,
            catalogue,
            allowed_refs=allowed_refs,
            selection_notes=selection_notes,
            requirement_statement=statement,
            package=package,
        )
        if re_reject is None:
            reject_category = None
        # else: keep the original gate rejection (resolution did not salvage)
    if reject_category is not None:
        rejection = _AssessmentRejection(
            requirement_id=candidate.requirement_id,
            stage=(
                "response_shape"
                if reject_category == "malformed_response"
                else "evidence_validation"
            ),
            category=reject_category,
            detail=(
                f"classification={candidate.classification}; "
                f"evidence_ref_count={len(candidate.evidence_refs)}; "
                f"has_interpretation={candidate.interpretation is not None}; "
                f"direct_claims={len(candidate.direct_implementation)}; "
                f"missing_claims={len(candidate.missing_functionality)}"
            ),
        )
        _log_assessment_rejection(rejection)
        return None, rejection
    assessment = _to_assessment(resolved_candidate, requirement, catalogue)
    return _apply_assessment_resolution(assessment, resolution), None


def _finalize_requirement_assessment(
    prior: RequirementSemanticAssessment,
    *,
    llm_assessment: RequirementSemanticAssessment | None,
    package: RequirementEvidencePackage | None,
) -> tuple[RequirementSemanticAssessment, bool]:
    """Authoritative final assessment for one requirement.

    Prefer a validated LLM assessment; otherwise retain the deterministic prior.
    Baseline recovery may then rewrite only insufficient/ambiguous rows to
    ``related_supporting``. Never overrides a conclusive accepted LLM outcome.
    """
    assessment = llm_assessment if llm_assessment is not None else prior
    recovered = _recover_related_supporting_from_baseline(
        assessment, package=package
    )
    if recovered is not None:
        return recovered, True
    return assessment, False


def _accepted_assessments(
    raw: Any,
    requirements: list[RequirementSemanticAssessment],
    catalogue: dict[str, dict[str, Any]],
    *,
    evidence_by_requirement: dict[str, list[str]] | None = None,
    selection_notes_by_requirement: dict[str, list[str]] | None = None,
    packages_by_id: dict[str, RequirementEvidencePackage] | None = None,
) -> tuple[dict[str, RequirementSemanticAssessment], list[_AssessmentRejection]]:
    """Collect validated LLM assessments for a raw batch (no prior/recovery merge)."""
    if not isinstance(raw, list):
        rejections: list[_AssessmentRejection] = []
        if raw not in (None, []):
            rejection = _AssessmentRejection(
                requirement_id=None,
                stage="response_shape",
                category="malformed_response",
                detail="assessments field was not a JSON array",
            )
            _log_assessment_rejection(rejection)
            rejections.append(rejection)
        return {}, rejections
    requirement_by_id = {item.requirement_id: item for item in requirements}
    accepted: dict[str, RequirementSemanticAssessment] = {}
    seen: set[str] = set()
    candidates, rejections = _collapse_raw_assessment_duplicates(raw)
    for candidate in candidates:
        requirement_id = candidate.requirement_id
        if requirement_id in seen:
            # Defensive: collapse should already ensure one candidate per id.
            rejection = _AssessmentRejection(
                requirement_id=requirement_id,
                stage="response_shape",
                category="duplicate_requirement_id",
                detail="duplicate assessment for the same requirement_id",
            )
            _log_assessment_rejection(rejection)
            rejections.append(rejection)
            continue
        if requirement_id not in requirement_by_id:
            rejection = _AssessmentRejection(
                requirement_id=requirement_id,
                stage="response_shape",
                category="unknown_requirement_id",
                detail="requirement_id was not in the assessed batch",
            )
            _log_assessment_rejection(rejection)
            rejections.append(rejection)
            continue
        package = None if packages_by_id is None else packages_by_id.get(requirement_id)
        # Prefer the package catalogue when assessing one AC at a time.
        active_catalogue = (
            _package_catalogue(package) if package is not None else catalogue
        )
        allowed_refs = (
            set(active_catalogue)
            if package is not None
            else (
                None
                if evidence_by_requirement is None
                else set(evidence_by_requirement.get(requirement_id, []))
            )
        )
        selection_notes = (
            _package_selection_notes(package, active_catalogue)
            if package is not None
            else (
                []
                if selection_notes_by_requirement is None
                else selection_notes_by_requirement.get(requirement_id, [])
            )
        )
        assessment, rejection = _finalize_llm_candidate(
            candidate,
            requirement=requirement_by_id[requirement_id],
            catalogue=active_catalogue,
            allowed_refs=allowed_refs,
            selection_notes=selection_notes,
            package=package,
        )
        if rejection is not None:
            rejections.append(rejection)
            continue
        if assessment is None:
            continue
        seen.add(requirement_id)
        accepted[requirement_id] = assessment
    return accepted, rejections


def _links(result: TaskScopeComparisonResult) -> dict[tuple[str, str], dict[str, str]]:
    understanding = (
        None
        if result.phase4_analysis is None
        else result.phase4_analysis.task_understanding
    )
    if understanding is None:
        return {}
    requirements = {
        item.requirement_id: item
        for item in understanding.requirements
        if item.kind == RequirementKind.EXPLICIT
    }
    found: dict[tuple[str, str], dict[str, str]] = {}
    for file_analysis in result.file_classifications:
        evidence = _evidence_text(file_analysis)
        if len(evidence) < _MIN_EVIDENCE:
            continue
        for requirement_id in file_analysis.related_requirement_ids:
            requirement = requirements.get(requirement_id)
            if requirement is None or len(requirement.statement.strip()) < _MIN_REQUIREMENT:
                continue
            found[(file_analysis.path, requirement_id)] = {
                "path": file_analysis.path,
                "requirement_id": requirement_id,
                "requirement": requirement.statement.strip(),
                "evidence": evidence,
            }
    return found


def _evidence_text(file_analysis: FileChangeAnalysis) -> str:
    parts = [file_analysis.path]
    for item in file_analysis.evidence:
        if item.detail:
            parts.append(item.detail)
        parts.append(item.reference)
    return "\n".join(parts)


def _accepted(raw: Any, links: dict[tuple[str, str], dict[str, str]]) -> tuple[list[str], int]:
    if not isinstance(raw, list):
        return [], 1 if raw not in (None, []) else 0
    accepted: list[str] = []
    rejected = 0
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if len(accepted) >= _MAX_RELATIONS:
            rejected += 1
            continue
        try:
            relation = _Relation.model_validate(item)
        except ValidationError:
            rejected += 1
            continue
        key = (relation.path.strip(), relation.requirement_id.strip())
        link = links.get(key)
        requirement_excerpt = " ".join(relation.requirement_excerpt.split())
        evidence_excerpt = " ".join(relation.evidence_excerpt.split())
        explanation = " ".join(relation.explanation.split())
        if (
            link is None
            or key in seen
            or not _contained(requirement_excerpt, link["requirement"])
            or not _contained(evidence_excerpt, link["evidence"])
            or relation.path.strip() not in explanation
            or not _contained(requirement_excerpt, explanation)
            or not _contained(evidence_excerpt, explanation)
            or _unsupported(explanation, link)
        ):
            rejected += 1
            continue
        seen.add(key)
        accepted.append(explanation)
    return accepted, rejected


def _unsupported(text: str, link: dict[str, str]) -> bool:
    allowed = f"{link['path']}\n{link['requirement']}\n{link['evidence']}".casefold()
    lowered = text.casefold()
    for word in ("depend", "task"):
        if word in lowered and word not in allowed:
            return True
    for fragment in re.findall(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+", text):
        if fragment.casefold() not in allowed:
            return True
    if re.search(r"req:[A-Za-z0-9_.:-]+", text) and link["requirement_id"] not in text:
        return True
    return False


def _contained(excerpt: str, source: str) -> bool:
    return " ".join(excerpt.casefold().split()) in " ".join(source.casefold().split())


def _limitation(result: TaskScopeComparisonResult, message: str) -> TaskScopeComparisonResult:
    if message in result.limitations:
        return result
    return result.model_copy(update={"limitations": [*result.limitations, message]})


def _semantic_limitation(
    result: TaskScopeComparisonResult, message: str
) -> TaskScopeComparisonResult:
    """Keep LLM availability notes out of Module 5/6 fields consumed by risk."""
    semantic = result.semantic_scope
    if semantic is None or message in semantic.limitations:
        return result
    updated_semantic = semantic.model_copy(
        update={"limitations": [*semantic.limitations, message]}
    )
    return result.model_copy(update={"semantic_scope": updated_semantic})
