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

import asyncio
import json
import logging
import re
from collections import Counter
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

from app.change_intelligence.analysis.scope_assessment_trace import (
    append_override,
    attach_trace,
    label_value,
)
from app.change_intelligence.analysis.scope_baseline_recovery import (
    _recover_related_supporting_from_baseline,
)
from app.change_intelligence.analysis.scope_inspection_refinement import (
    refine_assessment_after_inspection,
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
    SemanticEvidenceCitation,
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


def _fulfilment_input_for_attributed_criteria(
    result: TaskScopeComparisonResult,
    attribution: dict,
) -> tuple[TaskScopeComparisonResult, dict[str, RequirementSemanticAssessment]]:
    """Drop criteria with no attributed hunk so the fulfilment judge is not asked."""
    from app.change_intelligence.analysis.hunk_scope_verdict import attributed_criteria

    held: dict[str, RequirementSemanticAssessment] = {}
    semantic = result.semantic_scope
    attributions = list(attribution.get("attributions") or [])
    if semantic is None or not attributions or any(not item.judged for item in attributions):
        return result, held
    served = attributed_criteria(attributions)
    kept: list[RequirementSemanticAssessment] = []
    for item in semantic.requirements:
        source = (item.source_kind or "").strip().lower()
        if (
            source in {"acceptance_criterion", "inferred_from_task", ""}
            and item.requirement_id not in served
        ):
            held[item.requirement_id] = item
        else:
            kept.append(item)
    if not held:
        return result, held
    return (
        result.model_copy(
            update={"semantic_scope": semantic.model_copy(update={"requirements": kept})}
        ),
        held,
    )


def _restore_unattributed_fulfilment(
    fulfilled: TaskScopeComparisonResult,
    attributed: TaskScopeComparisonResult,
    held: dict[str, RequirementSemanticAssessment],
) -> TaskScopeComparisonResult:
    if not held or fulfilled.semantic_scope is None or attributed.semantic_scope is None:
        return fulfilled
    judged = {item.requirement_id: item for item in fulfilled.semantic_scope.requirements}
    merged = [
        held.get(item.requirement_id) or judged.get(item.requirement_id) or item
        for item in attributed.semantic_scope.requirements
    ]
    packaged = package_semantic_scope_assessments(
        merged, list(fulfilled.semantic_scope.limitations)
    )
    packaged = packaged.model_copy(
        update={"scope_decision": fulfilled.semantic_scope.scope_decision}
    )
    return fulfilled.model_copy(update={"semantic_scope": packaged})


_FULFILMENT_TO_CLASSIFICATION = {
    "delivered_by_pr": SemanticFulfilmentClassification.IMPLEMENTS,
    "partially_delivered": SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
    "already_on_base": SemanticFulfilmentClassification.RELATED_SUPPORTING,
    "not_delivered": SemanticFulfilmentClassification.NOT_IMPLEMENTED,
    "unproven": SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
}


def _hunk_citations(
    evidence: dict,
    requirement_id: str,
) -> list[SemanticEvidenceCitation]:
    citations: list[SemanticEvidenceCitation] = []
    for kind, rows in (
        ("implementation_hunk", evidence.get("implementation_hunks") or []),
        ("test_hunk", evidence.get("test_hunks") or []),
    ):
        for hunk in rows:
            hunk_id = str(hunk.get("hunk_id") or "")
            path = str(hunk.get("path") or hunk_id or "hunk")
            lines = hunk.get("evidence_lines") or hunk.get("changed_lines") or []
            excerpt = "\n".join(str(line) for line in lines)
            raw_symbol = hunk.get("enclosing_symbol")
            symbol = None if raw_symbol is None else (str(raw_symbol).strip() or None)
            citations.append(
                SemanticEvidenceCitation(
                    kind=kind,
                    evidence_id=hunk_id or None,
                    reference=path,
                    origin=ScopeEvidenceOrigin.DIRECT,
                    excerpt=excerpt or None,
                    path=path,
                    symbol_stable_key=symbol,
                    requirement_id=requirement_id,
                    detail=str(hunk.get("what_it_does") or "") or None,
                )
            )
    return citations


def _baseline_citations(
    excerpts: list[dict[str, str]],
    requirement_id: str,
) -> list[SemanticEvidenceCitation]:
    citations: list[SemanticEvidenceCitation] = []
    for index, item in enumerate(excerpts[:3], start=1):
        path = str(item.get("path") or "baseline")
        excerpt = str(item.get("excerpt") or "").strip()
        if not excerpt:
            continue
        citations.append(
            SemanticEvidenceCitation(
                kind="baseline_excerpt",
                evidence_id=f"{requirement_id}:baseline:{index}",
                reference=path,
                origin=ScopeEvidenceOrigin.DIRECT,
                excerpt=excerpt,
                path=path,
                requirement_id=requirement_id,
            )
        )
    return citations


def _has_attributed_card_evidence(citations: list[SemanticEvidenceCitation]) -> bool:
    return any(
        (item.excerpt or "").strip()
        for item in citations
        if item.kind in {"implementation_hunk", "test_hunk"}
    )


def _baseline_excerpts_for(package, statement: str = "") -> list[dict[str, str]]:
    """Minimal baseline excerpts for already-on-base checks.

    Uses confirmed baseline-proof items, not only ``revision_role == "base"``.
    Unchanged head excerpts can prove the same pre-existing behaviour.
    """
    from app.change_intelligence.analysis.scope_assessment_utils import (
        _item_is_baseline_proof,
        _requirement_distinctive_terms,
    )

    if package is None:
        return []
    terms = _requirement_distinctive_terms(statement, package=package) if statement else set()
    ranked: list[tuple[int, object]] = []
    for item in package.items:
        if not _item_is_baseline_proof(item):
            continue
        blob = f"{item.path} {item.symbol_name or ''} {item.excerpt or ''}".lower()
        score = sum(1 for term in terms if term in blob)
        ranked.append((score, item))
    ranked.sort(key=lambda row: row[0], reverse=True)
    excerpts: list[dict[str, str]] = []
    for _, item in ranked[:6]:
        excerpts.append(
            {
                "path": item.path,
                "excerpt": (item.excerpt or "")[:800],
            }
        )
    return excerpts


NEEDS_REVIEW_EXPLANATION = "Needs review: judges disagreed"


def _voted_assessment(
    item: RequirementSemanticAssessment,
    results: list[tuple[str, RequirementSemanticAssessment]],
    first_run: dict[str, Any],
) -> RequirementSemanticAssessment:
    """Majority label across fulfilment judge runs; no majority is needs_review.

    Each run's label is the final one, after every deterministic check. The
    published assessment is the first run that carries the majority label.
    """
    from app.change_intelligence.schemas.semantic_scope import ScopeAssessmentOverride

    labels = [label for label, _ in results]
    winner, count = Counter(labels).most_common(1)[0]
    if len(results) == 1 or count * 2 > len(results):
        chosen = next(assessment for label, assessment in results if label == winner)
        trace = chosen.assessment_trace
        if trace is None:
            return chosen
        return chosen.model_copy(
            update={"assessment_trace": trace.model_copy(update={"fulfilment_votes": labels})}
        )
    runs = "; ".join(
        f"run {index}: {label} ({assessment.explanation})"
        for index, (label, assessment) in enumerate(results, start=1)
    )
    review = item.model_copy(
        update={
            "classification": SemanticFulfilmentClassification.NEEDS_REVIEW,
            "explanation": f"{NEEDS_REVIEW_EXPLANATION}. {runs}",
            "assessment_method": "llm",
            "certainty": EvidenceCertainty.LOW,
            "evidence": [],
            "related_paths": [],
            "missing_functionality": [],
            "fulfilment_notes": [],
        }
    )
    traced = attach_trace(
        review,
        prompt=first_run["prompt"],
        raw_llm_reply=first_run["raw_reply"],
        gate_decision="judges_disagreed",
        label_before_post_processing=None,
        extra_overrides=[
            ScopeAssessmentOverride(
                component="fulfilment_votes",
                from_label=labels[0],
                to_label="needs_review",
                reason="fulfilment judges disagreed: " + ", ".join(labels),
            )
        ],
    )
    trace = traced.assessment_trace
    if trace is None:
        return traced
    return traced.model_copy(
        update={
            "assessment_trace": trace.model_copy(
                update={"fulfilment_votes": labels, "judge_model": first_run.get("model")}
            )
        }
    )


async def _assess_hunk_fulfilment(
    result: TaskScopeComparisonResult,
    attribution: dict,
    llm: LLMService | None,
) -> TaskScopeComparisonResult:
    """Judge fulfilment from attributed hunks. Does not change the scope verdict."""
    from app.change_intelligence.analysis.callee_bodies import (
        callee_bodies,
        function_definitions,
    )
    from app.change_intelligence.analysis.fulfilment_judge import (
        ALREADY_ON_MAIN_NOT_VERIFIED,
        apply_baseline_consistency,
        apply_case_coverage,
        apply_card_evidence_consistency,
        apply_fulfilment_guards,
        apply_label_consistency,
        apply_pr_code_consistency,
        apply_unverified_dependency_consistency,
        criterion_evidence,
        judge_fulfilment_batch,
        pr_context_hunks,
        supplied_evidence_text,
    )
    from app.change_intelligence.analysis.scope_assessment_trace import attach_trace
    from app.change_intelligence.analysis.semantic_scope import (
        package_semantic_scope_assessments,
    )
    from app.change_intelligence.schemas.semantic_scope import ScopeAssessmentOverride

    semantic = result.semantic_scope
    spine = result.evidence_spine
    if semantic is None or spine is None:
        return result
    hunks = list(attribution.get("hunks") or [])
    attributions = list(attribution.get("attributions") or [])
    judged = bool(attributions) and all(item.judged for item in attributions)
    packages_by_id = {
        package.requirement_id: package
        for package in spine.requirement_evidence_packages or []
    }
    task = spine.task
    title = task.title if task is not None and task.title else ""
    description = None if task is None else task.description
    pending: list[dict] = []
    decided: dict[str, RequirementSemanticAssessment] = {}
    evidence_by_id: dict[str, dict] = {}

    head_sources = dict(spine.head_sources or {})
    for context_item in spine.repository_context:
        if not context_item.truncated:
            head_sources.setdefault(context_item.path, context_item.content)
    for hunk in hunks:
        if hunk.head_source:
            head_sources[hunk.path] = hunk.head_source
    definitions = function_definitions(head_sources)

    def _with_callees(row: dict) -> dict:
        called = callee_bodies(
            [
                *row.get("implementation_hunks", []),
                *row.get("pr_context_hunks", []),
            ],
            head_sources,
            index=definitions,
        )
        return {**row, "called_functions": called} if called else row

    judged_ids = {item[0] for item in _acceptance_criteria(result)}
    for item in semantic.requirements:
        if item.requirement_id not in judged_ids:
            decided[item.requirement_id] = item
            continue
        package = packages_by_id.get(item.requirement_id)
        evidence = criterion_evidence(
            item.requirement_id,
            hunks=hunks,
            attributions=attributions,
            baseline_excerpts=_baseline_excerpts_for(package, item.statement),
        )
        evidence["evidence_inspected"] = judged and bool(hunks)
        evidence_by_id[item.requirement_id] = evidence
        if not evidence["evidence_inspected"]:
            decided[item.requirement_id] = item.model_copy(
                update={
                    "classification": SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
                    "explanation": "Pull-request hunks could not be inspected.",
                    "assessment_method": "deterministic",
                    "certainty": EvidenceCertainty.LOW,
                }
            )
            continue
        if not evidence["has_implementation"] and not evidence["has_asserting_test"]:
            baseline = []
            if package is not None:
                baseline = _package_baseline_establishes_behaviour(package, item.statement)
            if baseline:
                baseline_evidence = _baseline_citations(
                    evidence["baseline_excerpts"], item.requirement_id
                )
                decided[item.requirement_id] = item.model_copy(
                    update={
                        "classification": SemanticFulfilmentClassification.RELATED_SUPPORTING,
                        "explanation": (
                            "No pull-request hunk was attributed to this criterion. "
                            "Baseline evidence already establishes the requested behaviour."
                        ),
                        "assessment_method": "deterministic",
                        "missing_functionality": [],
                        "certainty": EvidenceCertainty.MEDIUM,
                        "evidence": baseline_evidence,
                        "related_paths": [
                            row.path for row in baseline_evidence if row.path
                        ],
                    }
                )
                continue
            context = pr_context_hunks(
                item.requirement_id, hunks=hunks, attributions=attributions
            )
            evidence["pr_context_hunks"] = context
            if (evidence["baseline_excerpts"] or context) and llm is not None:
                pending.append(
                    _with_callees(
                        {
                            "requirement_id": item.requirement_id,
                            "statement": item.statement,
                            **{
                                key: evidence[key]
                                for key in (
                                    "implementation_hunks",
                                    "test_hunks",
                                    "baseline_excerpts",
                                )
                            },
                            **({"pr_context_hunks": context} if context else {}),
                        }
                    )
                )
                continue
            decided[item.requirement_id] = item.model_copy(
                update={
                    "classification": SemanticFulfilmentClassification.NOT_IMPLEMENTED,
                    "explanation": (
                        "No pull-request hunk was attributed to this criterion, "
                        "so the pull request contribution is none."
                    ),
                    "assessment_method": "deterministic",
                    "certainty": EvidenceCertainty.MEDIUM,
                    "evidence": [],
                    "related_paths": [],
                }
            )
            continue
        pending.append(
            _with_callees(
                {
                    "requirement_id": item.requirement_id,
                    "statement": item.statement,
                    "implementation_hunks": evidence["implementation_hunks"],
                    "test_hunks": evidence["test_hunks"],
                    "baseline_excerpts": evidence["baseline_excerpts"],
                }
            )
        )

    from app.change_intelligence.analysis.scope_judge_settings import load_scope_judge_settings

    async def cast() -> dict[str, Any]:
        (
            labels,
            prompt,
            raw_reply,
            error,
            diagnostics,
            run,
        ) = await judge_fulfilment_batch(
            llm,
            title=title,
            description=description,
            criteria=pending,
        )
        if run.get("fallback"):
            attribution.setdefault("fallbacks", []).append(
                {"stage": "fulfilment", **run["fallback"]}
            )
        return {
            "labels": labels,
            "prompt": prompt,
            "raw_reply": raw_reply,
            "error": error,
            "diagnostics": diagnostics,
            "model": run.get("model"),
        }

    by_id = {item.requirement_id: item for item in semantic.requirements}
    # One judge call sees every criterion's code, so any of it may be quoted.
    supplied_in_call = "\n".join(supplied_evidence_text(row) for row in pending)
    shown_in_call = frozenset(
        name
        for row in pending
        for called in row.get("called_functions") or []
        for name in (str(called.get("function") or ""), str(called.get("function") or "").rsplit(".", 1)[-1])
        if name
    )

    def assess(row: dict, ballot: dict[str, Any]) -> tuple[str, RequirementSemanticAssessment]:
        """One judge run's final label and assessment for one criterion."""
        requirement_id = row["requirement_id"]
        item = by_id[requirement_id]
        evidence = evidence_by_id[requirement_id]
        judged_labels = ballot["labels"]
        judge_error = ballot["error"]
        prompt = ballot["prompt"]
        raw_reply = ballot["raw_reply"]
        fulfilment_model = ballot["model"]
        raw = judged_labels.get(requirement_id) or {
            "label": "unproven",
            "rationale": "Fulfilment evidence could not be judged.",
        }
        cases = list(raw.get("cases") or [])
        missing_behaviour = list(raw.get("missing_behaviour") or []) or [
            row["case"] for row in cases if not row["holds_after_pr"]
        ]
        notes = list(raw.get("notes") or [])
        label, rationale, guard = apply_fulfilment_guards(
            evidence, raw["label"], raw["rationale"]
        )
        if judge_error and not evidence["evidence_inspected"]:
            label = "unproven"
        label, rationale, consistency = apply_label_consistency(
            label, rationale, missing_behaviour, cases
        )
        label, rationale, coverage_check, uncovered = apply_case_coverage(
            label, rationale, cases, supplied_in_call
        )
        mentioned = " ".join(missing_behaviour).casefold()
        missing_behaviour = [
            *missing_behaviour,
            *(case for case in uncovered if case.casefold() not in mentioned),
        ]
        unverified = list(raw.get("unverified_dependencies") or [])
        label, rationale, dependency_check = apply_unverified_dependency_consistency(
            label,
            rationale,
            notes=notes,
            unverified_dependencies=unverified,
            cases=cases,
            has_own_implementation=bool(evidence["has_implementation"]),
            shown_functions=shown_in_call,
        )
        if dependency_check is not None and not missing_behaviour:
            missing_behaviour = [
                "depends on behaviour of other code that was not verified: "
                + ("; ".join(unverified) or rationale)
            ]
        pr_code = bool(evidence["has_implementation"] or evidence.get("pr_context_hunks"))
        label, rationale, pr_code_check = apply_pr_code_consistency(
            label,
            rationale,
            pr_changes_criterion_code=pr_code or bool(evidence["has_asserting_test"]),
        )
        label, rationale, baseline_check = apply_baseline_consistency(
            label,
            rationale,
            list(raw.get("baseline_lines") or []),
            evidence.get("baseline_excerpts") or [],
            criterion_has_own_implementation=bool(evidence["has_implementation"]),
        )
        if (
            baseline_check is not None
            and label == "delivered_by_pr"
            and not evidence["has_asserting_test"]
            and "not covered by a test" not in notes
        ):
            notes.append("not covered by a test")
        if (
            baseline_check is not None
            and label == "not_delivered"
            and ALREADY_ON_MAIN_NOT_VERIFIED not in notes
        ):
            notes.append(ALREADY_ON_MAIN_NOT_VERIFIED)
        citations = _hunk_citations(evidence, requirement_id)
        if not citations and evidence.get("pr_context_hunks"):
            # Implicitly satisfied criteria cite the code they hold through.
            citations = _hunk_citations(
                {"implementation_hunks": evidence["pr_context_hunks"]}, requirement_id
            )
        label, rationale, card_check = apply_card_evidence_consistency(
            label,
            rationale,
            has_card_evidence=_has_attributed_card_evidence(citations),
            has_own_hunks=bool(evidence["implementation_hunks"] or evidence["test_hunks"]),
        )
        classification = _FULFILMENT_TO_CLASSIFICATION[label]
        if label in {"delivered_by_pr", "partially_delivered"}:
            card_evidence = citations
        elif label == "already_on_base":
            card_evidence = _baseline_citations(
                evidence.get("baseline_excerpts") or [], requirement_id
            )
        else:
            card_evidence = []
        related_paths = [row.path for row in card_evidence if row.path]
        direct = [
            str(hunk.get("what_it_does") or "").strip()
            for hunk in evidence.get("implementation_hunks") or []
            if str(hunk.get("what_it_does") or "").strip()
        ]
        # Only what a judge reported missing; never the statement or rationale.
        if label in {"delivered_by_pr", "already_on_base"}:
            missing = []
        else:
            missing = missing_behaviour or list(item.missing_functionality)
        updated = item.model_copy(
            update={
                "classification": classification,
                "explanation": rationale,
                "assessment_method": "llm" if llm is not None and not judge_error else "deterministic",
                "certainty": EvidenceCertainty.HIGH
                if label != "unproven"
                else EvidenceCertainty.LOW,
                "evidence": card_evidence,
                "related_paths": related_paths,
                "direct_implementation": direct or item.direct_implementation,
                "missing_functionality": missing,
                "fulfilment_notes": notes,
            }
        )
        extra = [
            ScopeAssessmentOverride(
                component=component,
                from_label=change["from_label"],
                to_label=change["to_label"],
                reason=change["reason"],
            )
            for component, change in (
                ("fulfilment_guard", guard),
                ("fulfilment_consistency", consistency),
                ("fulfilment_case_coverage", coverage_check),
                ("fulfilment_dependency_consistency", dependency_check),
                ("fulfilment_pr_code_consistency", pr_code_check),
                ("fulfilment_baseline_consistency", baseline_check),
                ("fulfilment_evidence", card_check),
            )
            if change is not None
        ]
        assessed = attach_trace(
            updated,
            prompt=prompt,
            raw_llm_reply=raw_reply,
            gate_decision="accepted" if not judge_error else "judge_failed",
            label_before_post_processing=raw["label"],
            extra_overrides=extra,
        )
        trace = assessed.assessment_trace
        if fulfilment_model and trace is not None:
            assessed = assessed.model_copy(
                update={"assessment_trace": trace.model_copy(update={"judge_model": fulfilment_model})}
            )
        return label, assessed

    ballots: list[dict[str, Any]] = []
    if pending and llm is not None:
        votes = load_scope_judge_settings().fulfilment_votes
        ballots = list(await asyncio.gather(*(cast() for _ in range(votes))))
        outcomes: dict[int, dict[str, tuple[str, RequirementSemanticAssessment]]] = {}

        def provider_failed(ballot: dict[str, Any]) -> bool:
            return str(ballot["error"] or "").startswith("AI provider unavailable")

        def counted() -> list[dict[str, Any]]:
            usable = [ballot for ballot in ballots if not ballot["error"]]
            if usable:
                return usable
            return [ballot for ballot in ballots if not provider_failed(ballot)][:1]

        def labels_of(ballot: dict[str, Any]) -> dict[str, str]:
            if id(ballot) not in outcomes:
                outcomes[id(ballot)] = {row["requirement_id"]: assess(row, ballot) for row in pending}
            return {key: value[0] for key, value in outcomes[id(ballot)].items()}

        def disagree() -> bool:
            runs = [labels_of(ballot) for ballot in counted()]
            return len(runs) >= 2 and any(len({run[key] for run in runs}) > 1 for key in runs[0])

        # With two runs, a third breaks a disagreement (or replaces a failed run).
        while (
            votes >= 2
            and len(ballots) < 3
            and not any(provider_failed(ballot) for ballot in ballots)
            and (len(counted()) < 2 or disagree())
        ):
            ballots.append(await cast())
        voters = counted()
        if not voters:
            failed = next(ballot for ballot in ballots if provider_failed(ballot))
            attribution["analysis_failed"] = True
            attribution["analysis_failure_reason"] = failed["error"]
            attribution["analysis_failure_diagnostics"] = failed["diagnostics"]
            return _publish_analysis_failed(result, attribution)
        for ballot in voters:
            labels_of(ballot)
        for row in pending:
            requirement_id = row["requirement_id"]
            decided[requirement_id] = _voted_assessment(
                by_id[requirement_id],
                [outcomes[id(ballot)][requirement_id] for ballot in voters],
                voters[0],
            )
    elif pending:
        unconfigured = {
            "labels": {},
            "prompt": None,
            "raw_reply": None,
            "error": "fulfilment judge was not configured",
            "diagnostics": None,
            "model": None,
        }
        for row in pending:
            decided[row["requirement_id"]] = assess(row, unconfigured)[1]

    merged = [
        decided.get(item.requirement_id) or item for item in semantic.requirements
    ]
    limitations = list(semantic.limitations)
    evidence_note = (
        "A delivered criterion had no attributed hunk evidence and was "
        "marked unproven."
    )
    if any(
        item.assessment_trace is not None
        and any(
            override.component == "fulfilment_evidence"
            for override in item.assessment_trace.overrides
        )
        for item in merged
    ):
        if evidence_note not in limitations:
            limitations.append(evidence_note)
    packaged = package_semantic_scope_assessments(merged, limitations)
    if semantic.scope_decision is not None:
        decision = semantic.scope_decision
        decision_notes = list(decision.limitations)
        if evidence_note in limitations and evidence_note not in decision_notes:
            decision_notes.append(evidence_note)
        packaged = packaged.model_copy(
            update={
                "scope_decision": decision.model_copy(update={"limitations": decision_notes}),
                "limitations": limitations,
            }
        )
    return result.model_copy(update={"semantic_scope": packaged})


async def assess_scope_fulfilment(
    result: TaskScopeComparisonResult,
    llm: LLMService | None,
) -> TaskScopeComparisonResult:
    """Attribute scope from hunks, then judge fulfilment from those hunks."""
    attributed, attribution = await _attribute_scope_hunks(result, llm)
    if attribution.get("analysis_failed"):
        return _publish_analysis_failed(attributed, attribution)
    attributions = list(attribution.get("attributions") or [])
    if attributions and all(item.judged for item in attributions):
        fulfilled = await _assess_hunk_fulfilment(attributed, attribution, llm)
        decision = None if fulfilled.semantic_scope is None else fulfilled.semantic_scope.scope_decision
        if decision is not None and decision.analysis_status == "analysis_failed":
            return fulfilled
        return _publish_hunk_scope_decision(fulfilled, attribution)
    judge_input, held = _fulfilment_input_for_attributed_criteria(attributed, attribution)
    fulfilled = await _assess_scope_fulfilment_batched(judge_input, llm)
    restored = _restore_unattributed_fulfilment(fulfilled, attributed, held)
    return _publish_hunk_scope_decision(restored, attribution)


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
        traced = [
            attach_trace(
                item,
                prompt=None,
                raw_llm_reply=None,
                gate_decision="not_run" if llm is None else "no_package",
                label_before_post_processing=label_value(item.classification),
            )
            for item in semantic.requirements
        ]
        semantic = semantic.model_copy(update={"requirements": traced})
        result = result.model_copy(update={"semantic_scope": semantic})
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

    judge_by_id: dict[str, dict[str, str | None]] = {}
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
            for item in requirements:
                judge_by_id[item.requirement_id] = {
                    "prompt": batch.prompt,
                    "raw_llm_reply": batch.raw_llm_reply,
                    "gate_decision": None,
                }
            if batch.raw_assessments is None:
                gate = (
                    "oversized_prompt"
                    if batch.failure_note == "oversized_prompt"
                    else (
                        "parse_failed"
                        if batch.parse_rejections
                        else (batch.failure_note or "llm_unavailable")
                    )
                )
                for item in requirements:
                    judge_by_id[item.requirement_id]["gate_decision"] = gate
                for parse_rejection in batch.parse_rejections:
                    # Preserve prior logging: synthetic fallback (parser returned
                    # no rejection) was appended without a log line.
                    if parse_rejection.detail != "provider response was not valid JSON":
                        _log_assessment_rejection(parse_rejection)
                    all_rejections.append(parse_rejection)
                if batch.failure_note and batch.failure_note not in {
                    "oversized_prompt",
                    "llm_not_configured",
                    "llm_timeout",
                    "llm_error",
                    "llm_unexpected_error",
                }:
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
            rejection_by_id = {
                item.requirement_id: item
                for item in rejections
                if item.requirement_id
            }
            for item in requirements:
                if item.requirement_id in accepted:
                    judge_by_id[item.requirement_id]["gate_decision"] = "accepted"
                elif item.requirement_id in rejection_by_id:
                    rejection = rejection_by_id[item.requirement_id]
                    judge_by_id[item.requirement_id]["gate_decision"] = (
                        f"rejected:{rejection.category}"
                    )
                else:
                    judge_by_id[item.requirement_id]["gate_decision"] = "rejected"

    # Single authority: one final assessment per requirement (LLM | prior → recovery).
    assessments_by_id: dict[str, RequirementSemanticAssessment] = {}
    recovered_count = 0
    for requirement_id, prior in priors_by_id.items():
        finalized, recovered = _finalize_requirement_assessment(
            prior,
            llm_assessment=llm_accepted.get(requirement_id),
            package=packages_by_id.get(requirement_id),
            llm_invoked=llm is not None,
        )
        judge = judge_by_id.get(requirement_id, {})
        accepted_llm = llm_accepted.get(requirement_id)
        label_before = label_value(
            accepted_llm.classification
            if accepted_llm is not None
            else prior.classification
        )
        gate = judge.get("gate_decision")
        if llm is None:
            gate = "not_run"
        elif gate is None:
            gate = "not_run"
        parser_notes = [
            note
            for note in (finalized.limitations or [])
            if note.startswith("ignored ")
        ]
        assessments_by_id[requirement_id] = attach_trace(
            finalized,
            prompt=judge.get("prompt"),
            raw_llm_reply=judge.get("raw_llm_reply"),
            gate_decision=gate,
            label_before_post_processing=label_before,
            parser_notes=parser_notes,
        )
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
    judge_unavailable = bool(failure_notes) or any(
        (judge_by_id.get(requirement_id) or {}).get("gate_decision")
        in {
            "parse_failed",
            "llm_not_configured",
            "llm_timeout",
            "llm_error",
            "llm_unexpected_error",
        }
        for requirement_id in priors_by_id
    )
    # A single unparsable reply leaves that criterion insufficient. It does not
    # erase accepted contribution labels on the other criteria. The verdict is
    # forced to insufficient only when the judge produced no accepted label.
    llm_failed = judge_unavailable and not llm_accepted
    if llm is not None and llm_failed:
        limitations.append(
            "Scope judge failed or could not be parsed; scope verdict is "
            "insufficient_evidence. Deterministic priors were not treated as judgements."
        )
    inspected = True
    complete = True
    changed_content_complete = True
    context_omitted = False
    for package in packages_by_id.values():
        if package.pr_change_inspection_complete is False:
            inspected = False
        if package.changed_content_complete is False:
            changed_content_complete = False
        if package.context_omitted:
            context_omitted = True
        if (
            package.retrieval_complete is False
            or package.baseline_candidate_inspection_complete is False
        ):
            complete = False
    updated_semantic = package_semantic_scope_assessments(
        list(assessments_by_id.values()), limitations
    )
    from app.change_intelligence.analysis.scope_decision import (
        build_scope_decision,
        missing_tests_limitation,
        overall_from_verdict,
    )

    changed_paths = [item.path for item in (spine.files or [])]
    contributing_paths = {
        path
        for item in assessments_by_id.values()
        if item.classification
        in {
            SemanticFulfilmentClassification.IMPLEMENTS,
            SemanticFulfilmentClassification.MODIFIED,
            SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
            SemanticFulfilmentClassification.CONTRADICTS,
        }
        for path in (item.related_paths or [])
    }
    unrelated_changed_path = bool(contributing_paths) and any(
        path not in contributing_paths for path in changed_paths
    )
    decision = build_scope_decision(
        list(assessments_by_id.values()),
        evidence_inspected=inspected,
        evidence_complete=complete,
        llm_failed=bool(llm is not None and llm_failed),
        limitations=limitations,
        all_changed_paths_inspected=inspected,
        unrelated_changed_path=unrelated_changed_path,
        changed_content_complete=changed_content_complete,
        context_omitted=context_omitted,
    )
    missing_tests = missing_tests_limitation(
        scope_verdict=decision.scope_verdict,
        changed_paths=changed_paths,
    )
    if missing_tests and missing_tests not in decision.limitations:
        decision = decision.model_copy(
            update={"limitations": [*decision.limitations, missing_tests]}
        )
        limitations = [*limitations, missing_tests]
    updated_semantic = updated_semantic.model_copy(
        update={
            "scope_decision": decision,
            "overall_classification": overall_from_verdict(decision.scope_verdict),
            "limitations": list(dict.fromkeys(limitations)),
        }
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
    llm_invoked: bool = False,
) -> tuple[RequirementSemanticAssessment, bool]:
    """Authoritative final assessment for one requirement.

    Prefer a validated LLM assessment; otherwise retain the deterministic prior.
    Baseline recovery may fill ``related_supporting`` only when the LLM did not
    run and the retained prior is still insufficient or ambiguous. It never
    rewrites an accepted LLM label or an unrelated label. Inspection refinement
    may add notes; it never rewrites an accepted LLM label.
    """
    assessment = llm_assessment if llm_assessment is not None else prior
    recovered = None
    if llm_assessment is None and not llm_invoked:
        recovered = _recover_related_supporting_from_baseline(
            assessment, package=package
        )
    if recovered is not None:
        return recovered, True
    refined = refine_assessment_after_inspection(assessment, package=package)
    if refined.classification != assessment.classification:
        refined = append_override(
            refined,
            component="scope_inspection_refinement",
            from_label=assessment.classification,
            to_label=refined.classification,
            reason=(
                refined.explanation
                or "Inspection refinement changed the retained label."
            ),
            evidence_ids=[
                citation.evidence_id
                for citation in refined.evidence
                if citation.evidence_id
            ],
        )
    return refined, False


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
    parser_notes: list[str] = []
    if len(requirements) == 1:
        expected = requirements[0].requirement_id
        kept: list[Any] = []
        matches = 0
        for index, item in enumerate(raw):
            if not isinstance(item, dict) or not item:
                parser_notes.append(
                    f"ignored empty assessment object at index {index}"
                )
                continue
            requirement_id = item.get("requirement_id") or item.get("id")
            if requirement_id != expected:
                parser_notes.append(
                    f"ignored extra assessment object at index {index} "
                    f"requirement_id={requirement_id!r}"
                )
                continue
            matches += 1
            kept.append(item)
        if matches > 1:
            keys = {
                json.dumps(item, sort_keys=True, default=str)
                for item in kept
            }
            if len(keys) == 1:
                for index in range(1, matches):
                    parser_notes.append(
                        f"ignored extra assessment object at matching index {index}"
                    )
                kept = kept[:1]
                matches = 1
        if matches != 1:
            rejection = _AssessmentRejection(
                requirement_id=expected,
                stage="response_shape",
                category="malformed_response",
                detail=(
                    "one requirement per batch requires exactly one assessment "
                    f"whose requirement_id matches; found {matches}"
                ),
            )
            _log_assessment_rejection(rejection)
            return {}, [rejection]
        raw = kept
    candidates, rejections = _collapse_raw_assessment_duplicates(raw)
    if parser_notes:
        rejections = list(rejections)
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
        if parser_notes:
            assessment = assessment.model_copy(
                update={
                    "limitations": list(
                        dict.fromkeys([*(assessment.limitations or []), *parser_notes])
                    )
                }
            )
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


def _acceptance_criteria(result: TaskScopeComparisonResult) -> list[tuple[str, str]]:
    semantic = result.semantic_scope
    if semantic is None:
        return []
    criteria: list[tuple[str, str]] = []
    inferred: list[tuple[str, str]] = []
    other: list[tuple[str, str]] = []
    for item in semantic.requirements:
        source = (item.source_kind or "").strip().lower()
        row = (item.requirement_id, item.statement)
        if source in {"acceptance_criterion", ""}:
            criteria.append(row)
        elif source == "inferred_from_task":
            inferred.append(row)
        elif source in {"description", "title"}:
            other.append(row)
    return criteria or inferred or other


def _inventory_from_result(result: TaskScopeComparisonResult):
    from app.change_intelligence.analysis.hunk_inventory import inventory_changed_files
    from app.change_intelligence.analysis.scope_judge_settings import load_scope_judge_settings

    spine = result.evidence_spine
    settings = load_scope_judge_settings()
    files: list[tuple[str, str | None]] = []
    sources: dict[str, str] = {}
    if spine is not None:
        for item in spine.files:
            files.append((item.path, item.diff_excerpt))
        for item in spine.repository_context:
            sources[item.path] = item.content
    if not files and result.phase4_analysis is not None:
        for item in result.phase4_analysis.file_analyses:
            files.append((item.path, item.diff_excerpt))
    return inventory_changed_files(
        files,
        head_sources=sources,
        context_lines=settings.hunk_context_lines,
    )


async def _attribute_scope_hunks(
    result: TaskScopeComparisonResult,
    llm: LLMService | None,
) -> tuple[TaskScopeComparisonResult, dict]:
    from app.change_intelligence.analysis.hunk_scope_verdict import attributed_criteria
    from app.change_intelligence.analysis.scope_attribution_judge import attribute_hunks
    from app.change_intelligence.analysis.scope_judge_settings import load_scope_judge_settings

    empty = {
        "attributions": [],
        "hunks": [],
        "prompt": "",
        "raw_reply": None,
        "model": load_scope_judge_settings().model,
        "disagreement": False,
        "limitations": [],
        "allowed_paths": [],
        "normalisations": [],
        "analysis_failed": False,
        "analysis_failure_reason": None,
    }
    if result.availability != ScopeComparisonAvailability.AVAILABLE:
        return result, empty
    spine = result.evidence_spine
    semantic = result.semantic_scope
    if spine is None or semantic is None:
        return result, empty
    hunks = _inventory_from_result(result)
    task = spine.task
    criteria = _acceptance_criteria(result)
    allowed_paths = list(getattr(task, "allowed_paths", []) or []) if task is not None else []
    judged = await attribute_hunks(
        llm,
        hunks,
        title=(task.title if task is not None and task.title else ""),
        description=None if task is None else task.description,
        criteria=criteria,
        allowed_paths=allowed_paths or None,
    )
    judged["hunks"] = hunks
    judged["allowed_paths"] = allowed_paths
    attributions = list(judged.get("attributions") or [])
    if not attributions or any(not item.judged for item in attributions):
        # Fulfilment still runs when hunks could not be judged. Scope stays insufficient.
        return result, judged
    served = attributed_criteria(attributions)
    packages = []
    for package in spine.requirement_evidence_packages or []:
        if package.requirement_id not in {item[0] for item in criteria}:
            packages.append(package)
            continue
        if package.requirement_id not in served:
            packages.append(package)
            continue
        hunk_notes = [
            (
                "PR-introduced hunk "
                f"{item.hunk_id} ({item.role}) at {item.path}: {item.what_it_does}"
            )
            for item in judged["attributions"]
            if package.requirement_id in item.serves_criteria
        ]
        packages.append(
            package.model_copy(
                update={"limitations": [*hunk_notes, *package.limitations]}
            )
        )
    updated_requirements = []
    packages_by_id = {
        package.requirement_id: package
        for package in spine.requirement_evidence_packages or []
    }
    for item in semantic.requirements:
        source = (item.source_kind or "").strip().lower()
        if source in {"acceptance_criterion", "inferred_from_task", ""} and item.requirement_id not in served:
            package = packages_by_id.get(item.requirement_id)
            baseline = []
            if package is not None:
                baseline = _package_baseline_establishes_behaviour(package, item.statement)
            if baseline:
                classification = SemanticFulfilmentClassification.RELATED_SUPPORTING
                explanation = (
                    "No pull-request hunk was attributed to this criterion. "
                    "Baseline evidence already establishes the requested behaviour."
                )
            else:
                classification = SemanticFulfilmentClassification.NOT_IMPLEMENTED
                explanation = (
                    "No pull-request hunk was attributed to this criterion, "
                    "so the pull request contribution is none."
                )
            updated_requirements.append(
                item.model_copy(
                    update={
                        "classification": classification,
                        "certainty": EvidenceCertainty.MEDIUM,
                        "explanation": explanation,
                        "assessment_method": "deterministic",
                        "pr_contribution": [],
                    }
                )
            )
        else:
            updated_requirements.append(item)
    updated_spine = spine.model_copy(update={"requirement_evidence_packages": packages})
    updated_semantic = semantic.model_copy(update={"requirements": updated_requirements})
    return (
        result.model_copy(
            update={"evidence_spine": updated_spine, "semantic_scope": updated_semantic}
        ),
        judged,
    )


def _publish_hunk_scope_decision(
    result: TaskScopeComparisonResult,
    attribution: dict,
) -> TaskScopeComparisonResult:
    from app.change_intelligence.analysis.hunk_scope_verdict import scope_verdict_from_hunks
    from app.change_intelligence.analysis.scope_decision import (
        NO_CRITERION_DELIVERED_NOTE,
        apply_scope_fulfilment_consistency,
        fulfilment_rollup,
        overall_from_verdict,
    )
    from app.change_intelligence.analysis.scope_judge_settings import load_scope_judge_settings
    from app.change_intelligence.schemas.semantic_scope import ScopeAssessmentOverride

    semantic = result.semantic_scope
    if semantic is None or semantic.scope_decision is None:
        return result
    settings = load_scope_judge_settings()
    verdict = scope_verdict_from_hunks(
        list(attribution.get("attributions") or []),
        allowed_paths=list(attribution.get("allowed_paths") or []) or None,
        disagreement=bool(attribution.get("disagreement")),
        variations=list(attribution.get("variations") or []),
    )
    fallbacks = list(attribution.get("fallbacks") or [])
    fallback_notes = list(
        dict.fromkeys(
            f"{item['stage'].capitalize()} judge switched from {item['fallback_from']} to "
            f"{item['fallback_to']} ({item['reason']})"
            for item in fallbacks
        )
    )
    limitations = list(semantic.scope_decision.limitations)
    for note in [
        *verdict.limitations,
        *list(attribution.get("limitations") or []),
        *fallback_notes,
    ]:
        if note not in limitations:
            limitations.append(note)
    fulfilment_summary = fulfilment_rollup(list(semantic.requirements))
    scope_verdict, scope_override = apply_scope_fulfilment_consistency(
        verdict.scope_verdict, fulfilment_summary
    )
    confidence = verdict.confidence
    in_review = [key for key, label in fulfilment_summary.items() if label == "needs_review"]
    if in_review:
        confidence = {"high": "medium"}.get(confidence, "low")
        statements = {item.requirement_id: item.statement for item in semantic.requirements}
        note = f"{NEEDS_REVIEW_EXPLANATION}: " + "; ".join(
            statements.get(key, key) for key in in_review
        )
        if note not in limitations:
            limitations.append(note)
    overrides = list(semantic.scope_decision.overrides)
    if scope_override is not None:
        overrides.append(
            ScopeAssessmentOverride(component="scope_fulfilment_consistency", **scope_override)
        )
        if NO_CRITERION_DELIVERED_NOTE not in limitations:
            limitations.append(NO_CRITERION_DELIVERED_NOTE)
    model = str(attribution.get("model") or settings.model)
    logger.info("scope decision judge model=%s verdict=%s", model, scope_verdict)
    attributions = []
    for item in attribution.get("attributions") or []:
        attributions.append(
            {
                "hunk_id": item.hunk_id,
                "path": item.path,
                "role": item.role,
                "serves_criteria": list(item.serves_criteria),
                "what_it_does": item.what_it_does,
                "evidence_lines": list(item.evidence_lines),
                "evidence_by_criterion": {
                    criterion_id: list(lines)
                    for criterion_id, lines in item.evidence_by_criterion
                },
                "path_kind": item.path_kind,
                "enclosing_symbol": item.enclosing_symbol,
            }
        )
    decision = semantic.scope_decision.model_copy(
        update={
            "scope_verdict": scope_verdict,
            "analysis_status": "ok",
            "analysis_failure_reason": None,
            "analysis_failure_diagnostics": None,
            "confidence": confidence,
            "overrides": overrides,
            "limitations": limitations,
            "fulfilment_summary": fulfilment_summary,
            "hunk_attributions": attributions,
            "file_labels": verdict.file_labels,
            "judge_model": model,
            "attribution_prompt": attribution.get("prompt") or None,
            "attribution_raw_reply": attribution.get("raw_reply"),
            "attribution_normalisations": list(attribution.get("normalisations") or []),
            "attribution_votes": attribution.get("votes"),
            "attribution_variations": list(attribution.get("variations") or []),
            "attribution_rejections": list(attribution.get("rejections") or []),
            "attribution_calls": list(attribution.get("calls") or []),
            "judge_fallbacks": fallbacks,
        }
    )
    traced = []
    for item in semantic.requirements:
        trace = item.assessment_trace
        if trace is not None and trace.judge_model is None:
            item = item.model_copy(
                update={"assessment_trace": trace.model_copy(update={"judge_model": model})}
            )
        traced.append(item)
    updated = semantic.model_copy(
        update={
            "scope_decision": decision,
            "overall_classification": overall_from_verdict(scope_verdict),
            "requirements": traced,
            "limitations": limitations,
        }
    )
    return result.model_copy(update={"semantic_scope": updated})


def _publish_analysis_failed(
    result: TaskScopeComparisonResult,
    attribution: dict,
) -> TaskScopeComparisonResult:
    semantic = result.semantic_scope
    if semantic is None or semantic.scope_decision is None:
        return result
    reason = str(attribution.get("analysis_failure_reason") or "AI provider unavailable")
    limitations = list(semantic.scope_decision.limitations)
    if reason not in limitations:
        limitations.append(reason)
    model = str(attribution.get("model") or "") or None
    decision = semantic.scope_decision.model_copy(
        update={
            "scope_verdict": None,
            "analysis_status": "analysis_failed",
            "analysis_failure_reason": reason,
            "analysis_failure_diagnostics": attribution.get("analysis_failure_diagnostics"),
            "confidence": "low",
            "limitations": limitations,
            "judge_model": model,
        }
    )
    updated = semantic.model_copy(
        update={
            "scope_decision": decision,
            "limitations": limitations,
        }
    )
    return result.model_copy(update={"semantic_scope": updated})
