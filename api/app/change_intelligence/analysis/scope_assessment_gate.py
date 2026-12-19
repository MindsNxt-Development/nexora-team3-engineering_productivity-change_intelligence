"""Assessment acceptance gate for Phase 8.2 scope fulfilment.

Validates schema, identity, citations, and claim grounding. Accepts or rejects
candidates without rewriting semantic classifications. Final classification
authority lives in ``scope_validation_llm._finalize_requirement_assessment``;
explicit preexisting resolution and baseline recovery remain outside this module.

Phase C3: novelty is consumed from the package catalogue
(``entry["novelty"]`` / package item ``novelty``). Behavioural-delta checks
validate requirement-relevant PR vs baseline *excerpts*; they are not a second
EvidenceNovelty classification system and must not remap catalogue novelty.

Phase C4.2: baseline comparison texts use C4.1 confirmed preexisting novelty
(plus cited supporting_only). Unknown ``baseline_source`` placeholders are
excluded. Empty baseline with missing/incomplete package baseline metadata
does not prove a behavioural delta or PR contribution via empty subtraction.

Phase C5.1: ``retrieval_complete`` (repository evidence) and
``baseline_complete`` (base-revision availability) are distinct. Absence
safeguards treat either inadequacy as unproven absence; they do not treat
missing baseline as missing current implementation.

Phase C5.2 / C5.2.2: ``not_implemented`` and ``partially_implements`` with
``missing_functionality`` are rejected under inadequate retrieval/baseline
(``incomplete_retrieval_blocks_absence`` / ``omitted_budget_blocks_absence``).
Do not rewrite partial assessments to ``implements``/``modified`` by clearing
missing claims — positive evidence alone is not proof of full fulfilment.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.change_intelligence.analysis.scope_json import (
    _AssessmentRejection,
    _normalize_assessment_item,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _BASELINE_BEHAVIOUR_MARKERS,
    _GENERIC_REQUIREMENT_TERMS,
    _RESTORE_CAPACITY_TERMS,
    _RETRIEVAL_STOPWORDS,
    _RETURN_BEHAVIOUR_TERMS,
    _STATE_RESTORATION_MARKERS,
    _baseline_item_eligible,
    _catalogue_entry_is_baseline_proof,
    _catalogue_entry_is_preexisting_or_supporting,
    _covering_baseline_items,
    _distinctive_terms_covered,
    _distinctive_terms_overlap,
    _excerpt_shows_return_state_restoration,
    _omission_blocks_baseline_items,
    _package_baseline_establishes_behaviour,
    _requirement_distinctive_terms,
    _retrieval_terms,
)
from app.change_intelligence.schemas.analysis import (
    EvidenceCertainty,
)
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

logger = logging.getLogger(__name__)


class _Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=500)
    evidence_refs: list[str] = Field(default_factory=list, max_length=32)


class _RequirementInterpretation(BaseModel):
    """Dynamic, domain-agnostic reading of one acceptance criterion."""

    model_config = ConfigDict(extra="forbid")

    expected_behaviour: str = Field(min_length=1, max_length=500)
    inputs_outputs: str = Field(default="", max_length=400)
    preconditions: str = Field(default="", max_length=400)
    state_changes: str = Field(default="", max_length=400)
    success_failure: str = Field(default="", max_length=400)
    error_handling: str = Field(default="", max_length=400)
    observable_evidence: str = Field(default="", max_length=400)


class _RequirementResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement_id: str = Field(min_length=1)
    classification: Literal[
        "implements",
        "modified",
        "partially_implements",
        "not_implemented",
        "related_supporting",
        "unrelated",
        "insufficient_evidence",
    ]
    rationale: str = Field(min_length=1, max_length=900)
    evidence_refs: list[str] = Field(default_factory=list, max_length=32)
    interpretation: _RequirementInterpretation | None = None
    direct_implementation: list[_Claim] = Field(default_factory=list, max_length=12)
    supporting_functionality: list[_Claim] = Field(default_factory=list, max_length=12)
    missing_functionality: list[_Claim] = Field(default_factory=list, max_length=12)
    unrelated_changes: list[_Claim] = Field(default_factory=list, max_length=12)


def _log_assessment_rejection(rejection: _AssessmentRejection) -> None:
    logger.info(
        "scope_validation_llm_rejection stage=%s category=%s requirement_id=%s detail=%s",
        rejection.stage,
        rejection.category,
        rejection.requirement_id or "-",
        rejection.detail,
    )

def _assessment_equivalence_key(candidate: _RequirementResult) -> tuple[Any, ...]:
    """Normalized identity for detecting identical duplicate assessments."""

    def _claims(claims: list[_Claim]) -> tuple[tuple[str, tuple[str, ...]], ...]:
        return tuple(
            (
                " ".join(claim.description.split()).casefold(),
                tuple(claim.evidence_refs),
            )
            for claim in claims
        )

    interpretation: tuple[str, ...] | None = None
    if candidate.interpretation is not None:
        interp = candidate.interpretation
        interpretation = (
            " ".join(interp.expected_behaviour.split()).casefold(),
            " ".join(interp.inputs_outputs.split()).casefold(),
            " ".join(interp.preconditions.split()).casefold(),
            " ".join(interp.state_changes.split()).casefold(),
            " ".join(interp.success_failure.split()).casefold(),
            " ".join(interp.error_handling.split()).casefold(),
            " ".join(interp.observable_evidence.split()).casefold(),
        )
    return (
        candidate.classification,
        " ".join(candidate.rationale.split()).casefold(),
        tuple(candidate.evidence_refs),
        interpretation,
        _claims(candidate.direct_implementation),
        _claims(candidate.supporting_functionality),
        _claims(candidate.missing_functionality),
        _claims(candidate.unrelated_changes),
    )

def _collapse_raw_assessment_duplicates(
    raw: list[Any],
) -> tuple[list[_RequirementResult], list[_AssessmentRejection]]:
    """Keep one assessment per requirement when duplicates are equivalent.

    Conflicting duplicates are rejected without choosing a winner. Schema-invalid
    entries are rejected individually and do not block a later valid sibling.
    """
    rejections: list[_AssessmentRejection] = []
    by_id: dict[str, list[_RequirementResult]] = {}
    order: list[str] = []
    for item in raw:
        normalized = _normalize_assessment_item(item)
        try:
            candidate = _RequirementResult.model_validate(normalized)
        except ValidationError as exc:
            rejection = _AssessmentRejection(
                requirement_id=_safe_requirement_id(
                    normalized if isinstance(normalized, dict) else item
                ),
                stage="schema_validation",
                category="malformed_response",
                detail=_schema_validation_detail(exc),
            )
            _log_assessment_rejection(rejection)
            rejections.append(rejection)
            continue
        requirement_id = candidate.requirement_id
        if requirement_id not in by_id:
            order.append(requirement_id)
            by_id[requirement_id] = []
        by_id[requirement_id].append(candidate)

    collapsed: list[_RequirementResult] = []
    for requirement_id in order:
        group = by_id[requirement_id]
        if len(group) == 1:
            collapsed.append(group[0])
            continue
        keys = {_assessment_equivalence_key(item) for item in group}
        if len(keys) == 1:
            # Identical duplicates — keep the first normalized assessment only.
            collapsed.append(group[0])
            continue
        rejection = _AssessmentRejection(
            requirement_id=requirement_id,
            stage="response_shape",
            category="duplicate_requirement_id",
            detail=(
                f"conflicting_duplicate_assessments count={len(group)}; "
                "refusing to choose between non-equivalent assessments"
            ),
        )
        _log_assessment_rejection(rejection)
        rejections.append(rejection)
    return collapsed, rejections

def _safe_requirement_id(item: Any) -> str | None:
    if isinstance(item, dict):
        value = item.get("requirement_id")
        if isinstance(value, str) and value.strip():
            return value.strip()[:120]
    return None

def _schema_validation_detail(exc: ValidationError) -> str:
    """Compact, non-sensitive schema failure summary (no raw provider payload)."""
    parts: list[str] = []
    for error in exc.errors()[:4]:
        location = ".".join(str(item) for item in error.get("loc", ())[:6]) or "assessment"
        kind = str(error.get("type") or "invalid")
        parts.append(f"{location}:{kind}")
    if not parts:
        return "assessment object failed schema validation"
    return "schema_validation " + "; ".join(parts)

def _unambiguous_package_ref_aliases(
    catalogue: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Map package field aliases → evidence_id when the alias is unique.

    Ambiguous aliases (e.g. a shared path used by several items) are omitted so
    fabricated or colliding citations remain rejected.
    """
    buckets: dict[str, set[str]] = {}
    for evidence_id, entry in catalogue.items():
        aliases = {evidence_id}
        for key in ("reference", "path", "symbol_stable_key", "symbol_name"):
            value = entry.get(key)
            if isinstance(value, str) and value.strip():
                aliases.add(value.strip())
        for alias in aliases:
            buckets.setdefault(alias, set()).add(evidence_id)
    return {
        alias: next(iter(ids))
        for alias, ids in buckets.items()
        if len(ids) == 1
    }

def _map_evidence_ref(
    ref: str,
    *,
    catalogue: dict[str, dict[str, Any]],
    aliases: dict[str, str],
) -> str:
    """Resolve one citation to a catalogue evidence_id when unambiguous."""
    text = ref.strip()
    if not text:
        return ref
    if text in catalogue:
        return text
    mapped = aliases.get(text)
    if mapped is not None:
        return mapped
    # reqev-1 / REQEV-1 → reqev-001 when that padded id exists in the package.
    match = re.fullmatch(r"reqev-(\d+)", text, flags=re.IGNORECASE)
    if match:
        padded = f"reqev-{int(match.group(1)):03d}"
        if padded in catalogue:
            return padded
    return text

def _canonicalize_ref_list(
    refs: list[str],
    *,
    catalogue: dict[str, dict[str, Any]],
    aliases: dict[str, str],
) -> list[str]:
    return list(
        dict.fromkeys(
            _map_evidence_ref(ref, catalogue=catalogue, aliases=aliases)
            for ref in refs
            if isinstance(ref, str) and ref.strip()
        )
    )

def _canonicalize_candidate_evidence_refs(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
) -> _RequirementResult:
    """Normalize citations onto package evidence_ids without inventing refs.

    - Unambiguous package aliases (unique path/reference/symbol) map to ids.
    - Claim-level refs that resolve into the package are unioned into top-level
      ``evidence_refs`` so valid package citations are not rejected solely for
      top-level/claim drift.
    - Ambiguous or unknown citations are left unchanged for strict rejection.
    """
    if not catalogue:
        return candidate
    aliases = _unambiguous_package_ref_aliases(catalogue)

    def _canon_claims(claims: list[_Claim]) -> list[_Claim]:
        rewritten: list[_Claim] = []
        for claim in claims:
            rewritten.append(
                claim.model_copy(
                    update={
                        "evidence_refs": _canonicalize_ref_list(
                            claim.evidence_refs,
                            catalogue=catalogue,
                            aliases=aliases,
                        )
                    }
                )
            )
        return rewritten

    direct = _canon_claims(candidate.direct_implementation)
    supporting = _canon_claims(candidate.supporting_functionality)
    missing = _canon_claims(candidate.missing_functionality)
    unrelated = _canon_claims(candidate.unrelated_changes)
    top = _canonicalize_ref_list(
        candidate.evidence_refs, catalogue=catalogue, aliases=aliases
    )
    for claim in (*direct, *supporting, *missing, *unrelated):
        for ref in claim.evidence_refs:
            if ref in catalogue and ref not in top:
                top.append(ref)
    return candidate.model_copy(
        update={
            "evidence_refs": top[:32],
            "direct_implementation": direct,
            "supporting_functionality": supporting,
            "missing_functionality": missing,
            "unrelated_changes": unrelated,
        }
    )

def _candidate_rejection_category(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    *,
    allowed_refs: set[str] | None = None,
    selection_notes: list[str] | None = None,
    requirement_statement: str = "",
    package: RequirementEvidencePackage | None = None,
) -> str | None:
    """Return a rejection category, or None when the candidate is valid."""
    references = candidate.evidence_refs
    if any(reference not in catalogue for reference in references):
        return "unsupported_evidence_reference"
    if allowed_refs is not None and not set(references).issubset(allowed_refs):
        return "unsupported_evidence_reference"
    if candidate.classification == "insufficient_evidence":
        # An unproven label may note missing behaviour. It must not also claim
        # direct implementation.
        if candidate.direct_implementation:
            return "malformed_response"
        return None

    incomplete = _package_retrieval_incomplete(package, selection_notes)
    if candidate.classification == "not_implemented" and incomplete:
        # Incomplete retrieval/baseline must not be treated as proof of absence.
        return "incomplete_retrieval_blocks_absence"
    if (
        candidate.classification == "partially_implements"
        and incomplete
        and candidate.missing_functionality
    ):
        # C5.2.2: unproven absence under incompleteness cannot stand, and
        # clearing missing claims to promote to implements/modified is unsafe.
        return "incomplete_retrieval_blocks_absence"

    omitted_changed_content = any(
        (
            "omitted by phase-2 retrieval budgets" in note.lower()
            or "additional matching implementation evidence was not included"
            in note.lower()
        )
        and ("diff" in note.lower() or "changed_symbol" in note.lower() or "decisive" in note.lower())
        for note in (selection_notes or [])
    )
    if candidate.classification != "insufficient_evidence" and omitted_changed_content:
        # Omitted changed content blocks absence conclusions. Neighbour or
        # baseline omissions do not reject a negative label.
        if candidate.classification == "not_implemented":
            return "omitted_budget_blocks_absence"
        if (
            candidate.classification == "partially_implements"
            and candidate.missing_functionality
        ):
            return "omitted_budget_blocks_absence"

    negative = candidate.classification in {"unrelated", "not_implemented"}
    inspected_changes = (
        package is not None and package.pr_change_inspection_complete is True
    ) or _package_has_diff(package)
    if not references:
        # A negative label may cite no implementation evidence when none exists,
        # provided the pull-request diff was inspected.
        if not (negative and inspected_changes):
            return "unsupported_evidence_reference"

    if candidate.classification in {"implements", "modified", "partially_implements"}:
        if candidate.interpretation is None:
            return "malformed_response"
        if not candidate.direct_implementation:
            return "malformed_response"
        if (
            candidate.classification == "partially_implements"
            and not candidate.missing_functionality
        ):
            return "malformed_response"
        if (
            candidate.classification in {"implements", "modified"}
            and candidate.missing_functionality
        ):
            return "malformed_response"
        if candidate.classification == "modified":
            # Modified requires both PR-relevant change and pre-existing baseline.
            if not (
                candidate.supporting_functionality
                or _has_pre_existing_or_supporting_citation(references, catalogue)
            ):
                return "invalid_evidence_role"
            # Unrelated edits in the same enclosing function are not enough —
            # require a requirement-relevant behavioural delta vs baseline.
            if not _has_requirement_relevant_behavioural_delta(
                candidate,
                catalogue,
                requirement_statement=requirement_statement,
                package=package,
            ):
                return "insufficient_behavioural_delta"
        if not _has_fulfilment_capable_citation(references, catalogue):
            return "invalid_evidence_role"
        if _is_test_coverage_requirement(requirement_statement) and not _has_matching_test_subject(
            references, catalogue, requirement_statement
        ):
            return "invalid_evidence_role"
        # Dependencies / supporting-only / pre-existing cannot be the only proof.
        # Unrelated PR diffs on the same file also do not count.
        if not _has_requirement_relevant_pr_contribution(
            candidate,
            catalogue,
            requirement_statement=requirement_statement,
            package=package,
            test_coverage=_is_test_coverage_requirement(requirement_statement),
        ):
            return "insufficient_pr_introduced_proof"
    elif candidate.classification == "related_supporting":
        # Pre-existing / supporting relation — never PR-introduced fulfilment.
        if candidate.interpretation is None:
            return "malformed_response"
        if candidate.direct_implementation:
            return "malformed_response"
        if _has_requirement_relevant_pr_contribution(
            candidate,
            catalogue,
            requirement_statement=requirement_statement,
            package=package,
            test_coverage=_is_test_coverage_requirement(requirement_statement),
        ):
            # If the model cites requirement-relevant PR proof, it must use
            # implements/modified/partially_implements rather than related_supporting.
            return "invalid_evidence_role"
        if not (
            candidate.supporting_functionality
            or _has_pre_existing_or_supporting_citation(references, catalogue)
        ):
            return "invalid_evidence_role"
        # Lexical covering is a recovery hint when the judge did not run.
        # A well-formed related_supporting reply that cites baseline evidence
        # is accepted without a second lexical covering decision.
    elif candidate.classification == "unrelated":
        if candidate.interpretation is None:
            return "malformed_response"
        if candidate.direct_implementation:
            return "malformed_response"
        cites_diff = _has_inspectable_changed_evidence(references, catalogue)
        if (
            not candidate.unrelated_changes
            and not cites_diff
            and not inspected_changes
        ):
            return "unsupported_evidence_reference"
    elif candidate.direct_implementation:
        return "malformed_response"
    elif candidate.classification == "not_implemented" and not candidate.missing_functionality:
        return "malformed_response"
    elif candidate.classification == "not_implemented":
        if candidate.interpretation is None:
            return "malformed_response"
        # Absence claims may cite inspected diffs, or cite nothing when the
        # inspected pull request contains no implementation evidence.
        if not _has_inspectable_changed_evidence(references, catalogue) and not (
            inspected_changes and not references
        ):
            if references and not _has_inspectable_changed_evidence(references, catalogue):
                return "unsupported_evidence_reference"
            if not inspected_changes:
                return "unsupported_evidence_reference"

    claims = [
        *candidate.direct_implementation,
        *candidate.supporting_functionality,
        *candidate.missing_functionality,
        *candidate.unrelated_changes,
    ]
    test_evidence_is_relevant = _is_test_coverage_requirement(requirement_statement)
    for claim in claims:
        claim_references = claim.evidence_refs or references
        if any(ref not in catalogue for ref in claim_references):
            return "unsupported_evidence_reference"
        if not set(claim_references).issubset(references):
            return "unsupported_evidence_reference"
        if allowed_refs is not None and not set(claim_references).issubset(allowed_refs):
            return "unsupported_evidence_reference"
        if claim in candidate.direct_implementation:
            if not _has_fulfilment_capable_citation(claim_references, catalogue):
                # A supporting citation alongside a fulfilment-capable PR diff
                # does not by itself invalidate an implements assessment.
                if not _has_fulfilment_capable_citation(references, catalogue):
                    return "invalid_evidence_role"
            if not test_evidence_is_relevant and not _has_non_test_implementation(
                claim_references, catalogue
            ):
                return "invalid_evidence_role"
            if test_evidence_is_relevant and not (
                _has_assertion_backed_test(claim_references, catalogue)
                or _has_non_test_implementation(claim_references, catalogue)
            ):
                return "invalid_evidence_role"
        if claim in candidate.missing_functionality and not test_evidence_is_relevant:
            if not _has_inspectable_changed_evidence(claim_references, catalogue) and not (
                candidate.classification in {"unrelated", "not_implemented"}
                and inspected_changes
                and not claim_references
            ):
                return "unsupported_evidence_reference"
            if _absence_claim_contradicted_by_citations(
                claim.description, claim_references, catalogue
            ):
                return "ungrounded_claims"
        if claim in candidate.direct_implementation:
            if not _claim_grounded_in_citations(
                claim.description, claim_references, catalogue
            ):
                return "ungrounded_claims"
        if _unsupported_paths(claim.description, claim_references, catalogue):
            return "ungrounded_claims"
    if _unsupported_paths(candidate.rationale, references, catalogue):
        return "ungrounded_claims"
    if candidate.classification in {
        "implements",
        "modified",
        "partially_implements",
    }:
        # Baseline-only / unrelated-diff attribution must not count as PR fulfilment.
        if _fulfilment_lacks_requirement_relevant_pr_contribution(
            candidate,
            catalogue,
            requirement_statement=requirement_statement,
            package=package,
            test_coverage=test_evidence_is_relevant,
        ):
            return "insufficient_pr_introduced_proof"
    return None

def _valid_candidate(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    *,
    allowed_refs: set[str] | None = None,
    selection_notes: list[str] | None = None,
    requirement_statement: str = "",
    package: RequirementEvidencePackage | None = None,
) -> bool:
    return (
        _candidate_rejection_category(
            candidate,
            catalogue,
            allowed_refs=allowed_refs,
            selection_notes=selection_notes,
            requirement_statement=requirement_statement,
            package=package,
        )
        is None
    )

# Control-flow / exception vocabulary shared by unrelated edits in the same file.
# Must not establish requirement-relevant PR novelty by itself.
_STRUCTURAL_BEHAVIOUR_TOKENS = frozenset(
    {
        "raise",
        "throw",
        "return",
        "returns",
        "returned",
        "assert",
        "error",
        "errors",
        "exception",
        "exceptions",
        "true",
        "false",
        "none",
        "null",
        "self",
        "cls",
    }
)

_ABSENCE_CLAIM_MARKERS: tuple[str, ...] = (
    "no implementation",
    "no explicit",
    "not implement",
    "not implemented",
    "there is no",
    "there was no",
    "missing",
    "absent",
    "does not check",
    "do not check",
    "doesn't check",
    "no check",
    "without checking",
    "never checks",
    "no validation",
    "not present",
)

def _absence_claim_contradicted_by_citations(
    description: str,
    claim_references: list[str],
    catalogue: dict[str, dict[str, Any]],
) -> bool:
    """Reject absence claims when cited fulfilment-capable excerpts show a guard."""
    lowered = " ".join((description or "").lower().split())
    if not any(marker in lowered for marker in _ABSENCE_CLAIM_MARKERS):
        return False
    for reference in claim_references:
        item = catalogue.get(reference) or {}
        if not item.get("fulfilment_capable"):
            continue
        excerpt = item.get("excerpt") or ""
        has_guard = bool(
            re.search(r"\braise\b|\bthrow\b|\breturn\b", excerpt, re.I)
        ) and bool(re.search(r"[<>]=?|==|\bif\b", excerpt))
        if has_guard:
            return True
        if re.search(r"\bif\b[\s\S]{0,240}\b(raise|throw)\b", excerpt, re.I):
            return True
    return False

def _claim_grounded_in_citations(
    description: str,
    claim_references: list[str],
    catalogue: dict[str, dict[str, Any]],
) -> bool:
    """Require direct claims to share meaningful tokens with cited excerpts."""
    claim_terms = _retrieval_terms(description) - {
        "function",
        "method",
        "code",
        "logic",
        "implementation",
        "behaviour",
        "behavior",
        "system",
        "check",
        "checks",
        "checked",
        "using",
        "uses",
        "used",
        "now",
        "also",
        "correctly",
        "explicitly",
    }
    if len(claim_terms) < 2:
        return True
    cited_terms: set[str] = set()
    for reference in claim_references:
        item = catalogue.get(reference) or {}
        cited_terms |= _retrieval_terms(item.get("excerpt") or "")
        cited_terms |= _retrieval_terms(item.get("path") or "")
        if item.get("symbol_name"):
            cited_terms |= _retrieval_terms(str(item.get("symbol_name")))
    return bool(claim_terms & cited_terms)

def _baseline_covers_requirement_behaviour(
    *,
    catalogue: dict[str, dict[str, Any]],
    requirement_statement: str,
    package: RequirementEvidencePackage | None,
    candidate: _RequirementResult,
) -> bool:
    """True when baseline/unchanged package evidence covers distinctive terms."""
    _ = catalogue
    if package is None:
        return False
    expected = ""
    if candidate.interpretation is not None:
        expected = candidate.interpretation.expected_behaviour
    return bool(
        _package_baseline_establishes_behaviour(
            package,
            requirement_statement,
            expected_behaviour=expected,
        )
    )

def _implements_only_from_preexisting_behaviour(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    *,
    requirement_statement: str = "",
    package: RequirementEvidencePackage | None,
) -> bool:
    """Backward-compatible alias for requirement-relevant PR contribution checks."""
    return _fulfilment_lacks_requirement_relevant_pr_contribution(
        candidate,
        catalogue,
        requirement_statement=requirement_statement,
        package=package,
        test_coverage=_is_test_coverage_requirement(requirement_statement),
    )

def _fulfilment_lacks_requirement_relevant_pr_contribution(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    *,
    requirement_statement: str = "",
    package: RequirementEvidencePackage | None,
    test_coverage: bool,
) -> bool:
    """True when implements/partially lacks PR evidence that supports *this* requirement.

    Unrelated fulfilment-capable diffs on the same path do not count. When baseline
    evidence already covers the requirement behaviour, the assessment should be
    treated as pre-existing rather than PR fulfilment.
    """
    if candidate.classification not in {
        "implements",
        "modified",
        "partially_implements",
    }:
        return False
    if package is None:
        return False
    if _has_requirement_relevant_pr_contribution(
        candidate,
        catalogue,
        requirement_statement=requirement_statement,
        package=package,
        test_coverage=test_coverage,
    ):
        return False
    return _baseline_covers_requirement_behaviour(
        catalogue=catalogue,
        requirement_statement=requirement_statement,
        package=package,
        candidate=candidate,
    )

def _catalogue_item_is_pr_fulfilment(item: dict[str, Any] | None) -> bool:
    """True when catalogue marks fulfilment-capable non-preexisting evidence.

    Reads canonical catalogue ``novelty`` and derived ``fulfilment_capable``;
    does not recalculate EvidenceNovelty.
    """
    if item is None or not item.get("fulfilment_capable"):
        return False
    novelty = str(item.get("novelty") or "")
    if novelty in {
        EvidenceNovelty.PRE_EXISTING.value,
        EvidenceNovelty.UNCHANGED.value,
    }:
        return False
    return True

def _behaviour_signal_tokens(*blobs: str) -> set[str]:
    """Requirement/evidence signals: tokens plus call/raise/guard identifiers."""
    signals: set[str] = set()
    for blob in blobs:
        if not blob:
            continue
        signals |= _retrieval_terms(blob)
        for match in re.finditer(
            r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]{2,})\s*\(", blob
        ):
            name = match.group(1).lower()
            if name not in _RETRIEVAL_STOPWORDS:
                signals.add(name)
        for match in re.finditer(
            r"\braise\s+([A-Za-z_][A-Za-z0-9_]{2,})", blob, flags=re.I
        ):
            signals.add(match.group(1).lower())
    return signals

def _requirement_behaviour_signals(
    candidate: _RequirementResult,
    requirement_statement: str,
    package: RequirementEvidencePackage | None,
) -> set[str]:
    blobs = [
        requirement_statement,
        package.statement if package is not None else "",
    ]
    if candidate.interpretation is not None:
        interp = candidate.interpretation
        blobs.extend(
            [
                interp.expected_behaviour,
                interp.inputs_outputs,
                interp.preconditions,
                interp.state_changes,
                interp.success_failure,
                interp.error_handling,
                interp.observable_evidence,
            ]
        )
    for claim in candidate.direct_implementation:
        blobs.append(claim.description)
    signals = _behaviour_signal_tokens(*blobs)
    distinctive = signals - _GENERIC_REQUIREMENT_TERMS
    return distinctive or signals

def _evidence_behaviour_signals(item: dict[str, Any]) -> set[str]:
    return _behaviour_signal_tokens(
        str(item.get("excerpt") or ""),
        str(item.get("path") or ""),
        str(item.get("symbol_name") or ""),
        str(item.get("reference") or ""),
    )

def _signals_relate(requirement_signals: set[str], evidence_signals: set[str]) -> bool:
    if not requirement_signals or not evidence_signals:
        return False
    if _distinctive_terms_overlap(requirement_signals, evidence_signals):
        return True
    # Shared non-generic identifiers (calls, exceptions, state tokens).
    shared = {
        token
        for token in requirement_signals & evidence_signals
        if len(token) >= 4 and token not in _GENERIC_REQUIREMENT_TERMS
    }
    return bool(shared)

_DECISION_FRAGMENT_RE = re.compile(
    r"\b(if|elif|else|raise|throw|return|assert)\b|[<>]=?|==|!=",
    flags=re.I,
)

def _decision_fragments(text: str) -> list[str]:
    """Return contiguous decision-bearing lines from an excerpt."""
    lines = (text or "").splitlines()
    fragments: list[str] = []
    current: list[str] = []
    added: list[str] = []
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("+") and not stripped.startswith("+++"):
            added.append(stripped[1:])
        if _DECISION_FRAGMENT_RE.search(line) or (
            current and (line.startswith((" ", "\t")) or not line.strip())
        ):
            current.append(line)
            continue
        if current:
            fragments.append("\n".join(current).strip())
            current = []
    if current:
        fragments.append("\n".join(current).strip())
    if added:
        fragments.append("\n".join(added).strip())
    return [item for item in fragments if item]

def _package_indicates_unreliable_baseline(
    package: RequirementEvidencePackage | None,
) -> bool:
    """True when package metadata says baseline comparison is not trustworthy.

    Used so empty baseline partitions do not prove PR behavioural novelty via
    token subtraction against nothing (C4.2). C5.1: keyed off
    ``baseline_complete``, not repository ``retrieval_complete``.
    """
    if package is None:
        return True
    if not package.baseline_complete:
        return True
    for note in package.limitations:
        lower = note.lower()
        if "baseline" in lower and (
            "not available" in lower
            or "cannot be confirmed" in lower
            or "unavailable" in lower
        ):
            return True
    for omit in package.omitted_evidence:
        if "baseline" in omit.lower():
            return True
    return False


def _baseline_comparison_texts(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    package: RequirementEvidencePackage | None,
) -> list[str]:
    """Collect excerpts for PR-vs-baseline behavioural comparison (C4.2).

    Only base-revision (or unchanged) excerpts prove baseline behaviour.
    Head-role modified bodies may still carry ``pre_existing`` novelty, but they
    can also contain PR-updated docstrings or guards and must not be compared as
    if they were the base revision. ``unknown`` is never admitted via kind.
    """
    texts: list[str] = []
    seen: set[str] = set()
    for ref in candidate.evidence_refs:
        entry = catalogue.get(ref)
        if entry is None or not _catalogue_entry_is_baseline_proof(entry):
            continue
        excerpt = str(entry.get("excerpt") or "")
        if excerpt and excerpt not in seen:
            seen.add(excerpt)
            texts.append(excerpt)
    if package is not None:
        for item in package.items:
            if not _baseline_item_eligible(item):
                continue
            excerpt = item.excerpt or ""
            if excerpt and excerpt not in seen:
                seen.add(excerpt)
                texts.append(excerpt)
    return texts


def _has_requirement_relevant_behavioural_delta(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    *,
    requirement_statement: str,
    package: RequirementEvidencePackage | None,
) -> bool:
    """True when PR-introduced evidence changes requirement-relevant decisions.

    An enclosing function changing is not enough: the PR-introduced decision
    fragments (conditions, raises, returns) must relate to the requirement and
    must not already appear unchanged in baseline/pre-existing excerpts.
    Shared structural tokens (raise/return/error) or domain nouns alone do not
    establish novelty when the distinctive behaviour is already in baseline.

    C4.2: empty/unreliable baseline must not make PR fragments look novel solely
    through subtraction against an empty baseline partition.
    """
    requirement_signals = _requirement_behaviour_signals(
        candidate, requirement_statement, package
    )
    if not requirement_signals:
        return False
    focused_requirement = (
        requirement_signals
        - _STRUCTURAL_BEHAVIOUR_TOKENS
        - _GENERIC_REQUIREMENT_TERMS
    ) or requirement_signals

    baseline_texts = _baseline_comparison_texts(candidate, catalogue, package)
    baseline_blob = "\n".join(baseline_texts)
    if not baseline_blob.strip() and _package_indicates_unreliable_baseline(package):
        # Missing/incomplete baseline is not proof of a behavioural delta.
        return False
    baseline_norm = re.sub(r"\s+", " ", baseline_blob).strip().casefold()
    baseline_signals = _behaviour_signal_tokens(baseline_blob)

    pr_refs = [
        reference
        for reference in candidate.evidence_refs
        if _catalogue_item_is_pr_fulfilment(catalogue.get(reference))
    ]
    for reference in pr_refs:
        item = catalogue.get(reference) or {}
        excerpt = str(item.get("excerpt") or "")
        for fragment in _decision_fragments(excerpt):
            frag_signals = _behaviour_signal_tokens(fragment)
            focused_frag = frag_signals - _STRUCTURAL_BEHAVIOUR_TOKENS
            if not _signals_relate(focused_requirement, focused_frag or frag_signals):
                continue
            frag_norm = re.sub(r"\s+", " ", fragment).strip().casefold()
            if len(frag_norm) < 12:
                continue
            if frag_norm and frag_norm in baseline_norm:
                continue
            # Requirement-relevant tokens in this fragment that are new vs baseline.
            novel = (focused_frag & focused_requirement) - baseline_signals
            if not novel:
                # Unchanged call-site / guard vocabulary resurfacing inside a
                # PR-touched enclosing function is not behavioural novelty.
                continue
            return True
    return False

def _baseline_signal_blob(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    package: RequirementEvidencePackage | None,
) -> str:
    """Concatenate confirmed baseline/pre-existing excerpts for comparisons (C4.2)."""
    return "\n".join(_baseline_comparison_texts(candidate, catalogue, package))

def _has_requirement_relevant_pr_contribution(
    candidate: _RequirementResult,
    catalogue: dict[str, dict[str, Any]],
    *,
    requirement_statement: str,
    package: RequirementEvidencePackage | None,
    test_coverage: bool,
) -> bool:
    """True when cited PR-introduced evidence supports this specific requirement.

    C4.2: when no confirmed baseline excerpts exist and the package marks
    baseline as missing/incomplete, do not treat empty-baseline token
    subtraction as proof of requirement-relevant PR novelty.
    """
    if test_coverage:
        return _has_pr_implementation_proof(
            candidate.evidence_refs,
            catalogue,
            test_coverage=True,
        )
    pr_refs = [
        reference
        for reference in candidate.evidence_refs
        if _catalogue_item_is_pr_fulfilment(catalogue.get(reference))
    ]
    if not pr_refs:
        return False

    requirement_signals = _requirement_behaviour_signals(
        candidate, requirement_statement, package
    )
    focused_requirement = (
        requirement_signals
        - _STRUCTURAL_BEHAVIOUR_TOKENS
        - _GENERIC_REQUIREMENT_TERMS
    ) or requirement_signals
    baseline_blob = _baseline_signal_blob(candidate, catalogue, package)
    if not baseline_blob.strip() and _package_indicates_unreliable_baseline(package):
        return False
    baseline_signals = _behaviour_signal_tokens(baseline_blob)

    def _pr_excerpt_has_novel_requirement_behaviour(item: dict[str, Any]) -> bool:
        excerpt = str(item.get("excerpt") or "")
        evidence_signals = _evidence_behaviour_signals(item) - _STRUCTURAL_BEHAVIOUR_TOKENS
        if not _signals_relate(focused_requirement, evidence_signals):
            return False
        # Unchanged behaviour that merely appears inside a PR-touched excerpt is
        # not PR contribution when baseline already carries those signals.
        novel = (evidence_signals & focused_requirement) - baseline_signals
        if novel:
            return True
        for fragment in _decision_fragments(excerpt):
            frag_signals = _behaviour_signal_tokens(fragment) - _STRUCTURAL_BEHAVIOUR_TOKENS
            if not _signals_relate(focused_requirement, frag_signals):
                continue
            if (frag_signals & focused_requirement) - baseline_signals:
                return True
        return False

    # Prefer direct claims that are grounded in PR-introduced citations.
    for claim in candidate.direct_implementation:
        claim_refs = claim.evidence_refs or list(candidate.evidence_refs)
        pr_claim_refs = [
            reference
            for reference in claim_refs
            if reference in pr_refs
        ]
        if not pr_claim_refs:
            continue
        if not _claim_grounded_in_citations(
            claim.description, pr_claim_refs, catalogue
        ):
            continue
        claim_signals = (
            _behaviour_signal_tokens(claim.description)
            - _STRUCTURAL_BEHAVIOUR_TOKENS
            - _GENERIC_REQUIREMENT_TERMS
        )
        if not _signals_relate(focused_requirement, claim_signals or _behaviour_signal_tokens(claim.description)):
            continue
        # Claim vocabulary that is already fully present in baseline does not
        # prove PR-introduced contribution (unchanged inactive checks, etc.).
        if claim_signals and not (claim_signals - baseline_signals):
            continue
        for reference in pr_claim_refs:
            item = catalogue.get(reference) or {}
            if _pr_excerpt_has_novel_requirement_behaviour(item):
                return True
            evidence_signals = _evidence_behaviour_signals(item)
            if _signals_relate(claim_signals or focused_requirement, evidence_signals):
                novel_claim = (claim_signals & focused_requirement) - baseline_signals
                if novel_claim:
                    return True

    # Fallback: PR excerpts themselves introduce requirement behaviour vs baseline.
    for reference in pr_refs:
        item = catalogue.get(reference) or {}
        if _pr_excerpt_has_novel_requirement_behaviour(item):
            return True
    return False

def _has_pre_existing_or_supporting_citation(
    references: list[str], catalogue: dict[str, dict[str, Any]]
) -> bool:
    """True when citations include supporting_only or confirmed preexisting novelty.

    C4.1: uses shared ``_catalogue_entry_is_preexisting_or_supporting`` — kind
    alone never implies preexisting; ``unknown`` never qualifies.
    """
    return any(
        _catalogue_entry_is_preexisting_or_supporting(catalogue.get(ref))
        for ref in references
    )

def _package_retrieval_incomplete(
    package: RequirementEvidencePackage | None,
    selection_notes: list[str] | None,
) -> bool:
    """True when absence must remain unproven (C5.1 / C5.2).

    Incomplete repository retrieval **or** incomplete baseline availability
    (or omitted evidence / selection notes) blocks ``not_implemented`` and
    ``partially_implements`` absence claims. Missing baseline is not treated
    as missing current implementation, and positive partial evidence is not
    rewritten into full fulfilment (C5.2.2).
    """
    if package is not None and package.pr_change_inspection_complete is True:
        # Every changed path was inspected. Incomplete neighbour/baseline
        # packaging lowers confidence; it does not forbid a negative label.
        return False
    if package is not None:
        if (
            not package.retrieval_complete
            or not package.baseline_complete
            or package.omitted_evidence
        ):
            return True
    notes = selection_notes or []
    return any(
        "retrieval is incomplete" in note.lower()
        or "omitted by phase-2 retrieval budgets" in note.lower()
        or (
            "baseline" in note.lower()
            and (
                "incomplete" in note.lower()
                or "not available" in note.lower()
                or "cannot be confirmed" in note.lower()
            )
        )
        for note in notes
    )

def _has_fulfilment_capable_citation(
    references: list[str], catalogue: dict[str, dict[str, Any]]
) -> bool:
    return any(
        catalogue.get(ref, {}).get("fulfilment_capable") for ref in references
    )

def _has_pr_implementation_proof(
    references: list[str],
    catalogue: dict[str, dict[str, Any]],
    *,
    test_coverage: bool,
) -> bool:
    """Reject dependency/pre-existing/test-name-only proof of fulfilment."""
    if test_coverage:
        return _has_assertion_backed_test(references, catalogue) or _has_non_test_implementation(
            references, catalogue
        )
    return _has_non_test_implementation(references, catalogue)

def _has_non_test_implementation(
    references: list[str], catalogue: dict[str, dict[str, Any]]
) -> bool:
    for ref in references:
        item = catalogue.get(ref)
        if item is None or not item.get("fulfilment_capable"):
            continue
        if item["kind"] == EvidenceItemKind.DIFF.value and not _is_test_path(item["path"]):
            return True
        if item["kind"] == EvidenceItemKind.HEAD_SOURCE.value and not _is_test_path(
            item["path"]
        ):
            return True
    return False

def _has_assertion_backed_test(
    references: list[str], catalogue: dict[str, dict[str, Any]]
) -> bool:
    for ref in references:
        item = catalogue.get(ref)
        if item is None:
            continue
        if item.get("assertions"):
            return True
        if (
            item["kind"] == EvidenceItemKind.TEST.value
            and item.get("fulfilment_capable")
        ):
            return True
        # Diff on a test path may include assertion lines in the excerpt.
        if (
            item["kind"] == EvidenceItemKind.DIFF.value
            and _is_test_path(item["path"])
            and re.search(r"\bassert\b|\.to(?:Be|Equal)|expect\s*\(", item["excerpt"], re.I)
        ):
            return True
    return False

def _package_has_diff(package: RequirementEvidencePackage | None) -> bool:
    if package is None:
        return False
    return any(
        item.kind == EvidenceItemKind.DIFF and (item.excerpt or "").strip()
        for item in package.items
    )


def _has_inspectable_changed_evidence(
    references: list[str], catalogue: dict[str, dict[str, Any]]
) -> bool:
    for ref in references:
        item = catalogue.get(ref)
        if item is None:
            continue
        if item["kind"] == EvidenceItemKind.DIFF.value:
            return True
        # Legacy catalogue kind used by explain-path helpers.
        if item["kind"] == "diff":
            return True
    return False

def _is_test_coverage_requirement(statement: str) -> bool:
    return bool(
        re.search(r"\b(test|tests|testing|coverage|unit|integration)\b", statement, re.I)
    )

def _has_matching_test_subject(
    references: list[str],
    catalogue: dict[str, dict[str, Any]],
    requirement_statement: str,
) -> bool:
    """Require test-coverage claims to cite assertion-backed tests for the subject.

    Test names and paths alone are insufficient; assertions (or assertion-bearing
    diffs) must be present. Feature-specific tests for another subject are rejected.
    """
    generic_terms = {
        "automated", "cover", "covers", "coverage", "integration", "relevant",
        "test", "tests", "testing", "unit", "operations", "operation",
    }
    subject_terms = _retrieval_terms(requirement_statement) - generic_terms
    if not subject_terms:
        return _has_assertion_backed_test(references, catalogue)

    for evidence_id in references:
        item = catalogue.get(evidence_id)
        if item is None:
            continue
        is_test_like = (
            item["kind"] in {EvidenceItemKind.TEST.value, EvidenceItemKind.DIFF.value, "diff"}
            and (_is_test_path(item["path"]) or item["kind"] == EvidenceItemKind.TEST.value)
        )
        if not is_test_like:
            continue
        if not (
            item.get("assertions")
            or re.search(r"\bassert\b|\.to(?:Be|Equal)|expect\s*\(", item["excerpt"], re.I)
        ):
            continue
        path_terms = _retrieval_terms(item["path"]) - {
            "api", "flow", "flows", "integration", "module", "modules",
            "repository", "service", "services", "test", "tests", "unit",
        }
        if path_terms:
            if subject_terms & path_terms:
                return True
            continue

        test_names = " ".join(
            re.findall(
                r"(?:async\s+)?def\s+(test_[A-Za-z0-9_]+)",
                item["excerpt"],
                re.M,
            )
        )
        assertion_blob = " ".join(item.get("assertions") or [])
        if subject_terms & (
            _retrieval_terms(f"{test_names} {assertion_blob}") - generic_terms
        ):
            return True
    return False

def _is_test_path(path: str) -> bool:
    lowered = path.lower().replace("\\", "/")
    name = lowered.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{lowered}"
        or lowered.startswith("tests/")
        or name.startswith("test_")
        or name.endswith("_test.py")
    )

def _unsupported_paths(
    text: str, references: list[str], catalogue: dict[str, dict[str, Any]]
) -> bool:
    allowed_paths = {catalogue[item]["path"].casefold() for item in references}
    for token in re.findall(r"[A-Za-z0-9_./-]+\.[A-Za-z0-9]+", text):
        if token.casefold() not in allowed_paths:
            return True
    return False

def _to_assessment(
    candidate: _RequirementResult,
    requirement: RequirementSemanticAssessment,
    catalogue: dict[str, dict[str, Any]],
) -> RequirementSemanticAssessment:
    citation_ids = list(dict.fromkeys(candidate.evidence_refs))
    symbol_kinds = {
        EvidenceItemKind.CHANGED_SYMBOL.value,
        "changed_symbol",
    }
    dependency_kinds = {
        EvidenceItemKind.DEPENDENCY.value,
        "dependency",
    }
    citations = [
        SemanticEvidenceCitation(
            kind=catalogue[item]["kind"],
            evidence_id=item,
            reference=catalogue[item]["reference"],
            origin=catalogue[item]["origin"],
            excerpt=catalogue[item]["excerpt"][:300],
            path=catalogue[item]["path"],
            requirement_id=candidate.requirement_id,
            symbol_stable_key=(
                (
                    catalogue[item].get("symbol_stable_key")
                    or catalogue[item]["reference"]
                )
                if catalogue[item]["kind"] in symbol_kinds
                else None
            ),
        )
        for item in citation_ids
    ]
    related_paths = sorted({catalogue[item]["path"] for item in citation_ids})
    related_symbols = sorted(
        {
            catalogue[item].get("symbol_stable_key") or catalogue[item]["reference"]
            for item in citation_ids
            if catalogue[item]["kind"] in symbol_kinds
        }
    )
    dependency_ids = [
        catalogue[item]["reference"]
        for item in citation_ids
        if catalogue[item]["kind"] in dependency_kinds
    ]
    classification = SemanticFulfilmentClassification(candidate.classification)
    explanation_parts: list[str] = []
    interpretation = candidate.interpretation
    if interpretation is not None:
        explanation_parts.append(
            f"Interpreted expected behaviour: {interpretation.expected_behaviour.strip()}."
        )
        if interpretation.inputs_outputs.strip():
            explanation_parts.append(
                f"Inputs/outputs: {interpretation.inputs_outputs.strip()}."
            )
        if interpretation.preconditions.strip():
            explanation_parts.append(
                f"Preconditions: {interpretation.preconditions.strip()}."
            )
        if interpretation.state_changes.strip():
            explanation_parts.append(
                f"State changes: {interpretation.state_changes.strip()}."
            )
        if interpretation.success_failure.strip():
            explanation_parts.append(
                f"Success/failure: {interpretation.success_failure.strip()}."
            )
        if interpretation.error_handling.strip():
            explanation_parts.append(
                f"Error handling: {interpretation.error_handling.strip()}."
            )
        if interpretation.observable_evidence.strip():
            explanation_parts.append(
                f"Observable evidence sought: "
                f"{interpretation.observable_evidence.strip()}."
            )
    explanation_parts.append(candidate.rationale.strip())
    if classification == SemanticFulfilmentClassification.RELATED_SUPPORTING:
        explanation_parts.append(
            "Assessment semantics: already implemented before this PR — "
            "not newly delivered by this PR."
        )
    elif classification == SemanticFulfilmentClassification.IMPLEMENTS:
        explanation_parts.append(
            "Assessment semantics: implemented by this PR (PR-introduced evidence)."
        )
    elif classification == SemanticFulfilmentClassification.MODIFIED:
        explanation_parts.append(
            "Assessment semantics: pre-existing behaviour was modified by this PR "
            "in a requirement-relevant way."
        )
    elif classification == SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS:
        explanation_parts.append(
            "Assessment semantics: partially completed by this PR."
        )
    elif classification == SemanticFulfilmentClassification.NOT_IMPLEMENTED:
        explanation_parts.append(
            "Assessment semantics: not completed by this PR based on "
            "inspected evidence."
        )
    if citation_ids:
        explanation_parts.append("Evidence: " + ", ".join(citation_ids))
    source_kind = getattr(requirement.source_kind, "value", requirement.source_kind)
    origin = _requirement_origin_for_source(str(source_kind or ""))
    expected = (
        interpretation.expected_behaviour.strip()
        if interpretation is not None
        else requirement.expected_behaviour
    )
    pr_contribution = [item.description for item in candidate.direct_implementation]
    preexisting = [item.description for item in candidate.supporting_functionality]
    actual_parts = [*pr_contribution, *preexisting]
    actual = "; ".join(actual_parts)[:500] if actual_parts else None
    return RequirementSemanticAssessment(
        requirement_id=candidate.requirement_id,
        statement=requirement.statement,
        source_kind=source_kind,
        classification=classification,
        certainty=(
            EvidenceCertainty.NONE
            if classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
            else EvidenceCertainty.MEDIUM
        ),
        explanation=" ".join(explanation_parts),
        related_paths=related_paths,
        related_symbols=related_symbols,
        supported_intents=pr_contribution,
        unsupported_intents=[item.description for item in candidate.missing_functionality],
        dependency_finding_ids=dependency_ids,
        evidence=citations,
        assessment_method="llm",
        direct_implementation=pr_contribution,
        supporting_functionality=preexisting,
        missing_functionality=[item.description for item in candidate.missing_functionality],
        unrelated_changes=[item.description for item in candidate.unrelated_changes],
        missing_evidence=[item.description for item in candidate.missing_functionality],
        limitations=[
            "LLM assessment is limited to the cited Phase-2 requirement evidence "
            "package items (paths, symbols, novelty, and assertions).",
            "Requirement interpretation is dynamic and domain-agnostic; no "
            "predefined business-intent catalogue was used.",
            "Feature existence is not treated as PR contribution; pre-existing "
            "behaviour is classified related_supporting (already implemented), "
            "not implements.",
        ],
        requirement_origin=origin,
        expected_behaviour=expected,
        actual_behaviour=actual,
        pr_contribution=pr_contribution,
        preexisting_behaviour=preexisting,
        already_present_before_pr=(
            preexisting
            if classification == SemanticFulfilmentClassification.RELATED_SUPPORTING
            else []
        ),
    )

def _requirement_origin_for_source(
    source_kind: str,
) -> Literal["explicit_acceptance_criterion", "inferred_from_task"] | None:
    source = (source_kind or "").strip().lower()
    if source in {"acceptance_criterion", ""}:
        return "explicit_acceptance_criterion"
    if source == "inferred_from_task":
        return "inferred_from_task"
    return None

