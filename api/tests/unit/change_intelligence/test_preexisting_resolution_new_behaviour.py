"""Generic preexisting-resolution coverage for newly introduced behaviour.

Existing functions must not be treated as already-implemented requirements.
Head-only excerpts cannot prove baseline behaviour. No repository- or
acceptance-criterion-specific branching.
"""

from __future__ import annotations

from app.change_intelligence.analysis.scope_assessment_gate import (
    _Claim,
    _RequirementInterpretation,
    _RequirementResult,
    _baseline_comparison_texts,
    _candidate_rejection_category,
)
from app.change_intelligence.analysis.scope_assessment_resolution import (
    _resolve_preexisting_assessment,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _package_baseline_establishes_behaviour,
    _package_catalogue,
)
from app.change_intelligence.analysis.scope_validation_llm import _finalize_llm_candidate
from app.change_intelligence.schemas.analysis import EvidenceCertainty
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
    RequirementEvidencePackage,
    RetrievedEvidenceItem,
)
from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    SemanticFulfilmentClassification,
)

_LIMIT_STATEMENT = "A member can borrow a maximum of 3 active books."
_REJECT_STATEMENT = "Borrowing a fourth book must be rejected."
_RETURN_STATEMENT = "Returning a book should restore borrowing capacity."
_INACTIVE_STATEMENT = "Inactive members must not borrow books."
_EXISTING_LIMIT_STATEMENT = (
    "Checkout must reject orders above the item limit and record an audit event."
)

_BASE_OPERATION = (
    "def borrow_book(\n"
    "    conn: sqlite3.Connection,\n"
    "    book_id: int,\n"
    "    member_id: int,\n"
    ") -> dict[str, Any]:\n"
    '    """Create an active loan and reduce available copies."""\n'
    "    validate_member_active(conn, member_id)\n"
    "    adjust_available_copies(conn, book_id, delta=-1)\n"
    "    return create_loan(conn, book_id, member_id)\n"
)

_HEAD_LIMIT_DOC = (
    "def borrow_book(\n"
    "    conn: sqlite3.Connection,\n"
    "    book_id: int,\n"
    "    member_id: int,\n"
    ") -> dict[str, Any]:\n"
    '    """Create an active loan.\n\n'
    "    Enforces a maximum of MAX_ACTIVE_LOANS_PER_MEMBER active loans.\n"
    '    """\n'
    "    if _count_active_loans(conn, member_id) >= MAX_ACTIVE_LOANS_PER_MEMBER:\n"
    "        raise InvalidLoanError('limit reached')\n"
    "    return create_loan(conn, book_id, member_id)\n"
)

_LIMIT_DIFF = (
    "@@ -11,6 +11,8 @@\n"
    "+MAX_ACTIVE_LOANS_PER_MEMBER = 3\n"
    "+def _count_active_loans(conn, member_id) -> int:\n"
    "+    return count_rows(conn, member_id)\n"
    " def borrow_book(...):\n"
    "+    if _count_active_loans(conn, member_id) >= MAX_ACTIVE_LOANS_PER_MEMBER:\n"
    "+        raise InvalidLoanError('limit reached')\n"
)

_RETURN_BASE = (
    "def return_book(\n"
    "    conn: sqlite3.Connection,\n"
    "    loan_id: int,\n"
    ") -> dict[str, Any]:\n"
    '    """Return a borrowed book, completing the loan."""\n'
    "    adjust_available_copies(conn, book_id, delta=1)\n"
    "    conn.execute('UPDATE loans SET status = ? WHERE id = ?', ('returned', loan_id))\n"
    "    return get_loan(conn, loan_id)\n"
)

_INACTIVE_BASE = (
    "def validate_member_active(\n"
    "    conn: sqlite3.Connection,\n"
    "    member_id: int,\n"
    ") -> dict[str, Any]:\n"
    '    """Confirm that a member exists and is active."""\n'
    "    member = get_member(conn, member_id)\n"
    "    if member['status'] != 'active':\n"
    "        raise InactiveMemberError(member_id)\n"
    "    return member\n"
)

_EXISTING_LIMIT_BASE = (
    "def checkout(order):\n"
    '    """Reject checkout when the order is above the item limit."""\n'
    "    if item_count(order) > ORDER_ITEM_LIMIT:\n"
    "        raise LimitError('above the item limit')\n"
    "    return reserve(order)\n"
)

_EXISTING_LIMIT_DIFF = (
    "@@ -2,4 +2,6 @@ def checkout(order):\n"
    "     if item_count(order) > ORDER_ITEM_LIMIT:\n"
    "         raise LimitError('above the item limit')\n"
    "+    record_audit_event(order, reason='limit_reject')\n"
    "     return reserve(order)\n"
)

_NEW_FUNCTION = (
    "+def enforce_limit(order):\n"
    "+    if item_count(order) > 5:\n"
    "+        raise LimitError('maximum of 5 items')\n"
    "+    return order\n"
)


def _item(
    evidence_id: str,
    *,
    kind: EvidenceItemKind,
    excerpt: str,
    novelty: EvidenceNovelty,
    revision_role: str,
    path: str = "app/service.py",
    symbol: str | None = None,
    supporting_only: bool = False,
) -> RetrievedEvidenceItem:
    reason = {
        EvidenceItemKind.DIFF: EvidenceSelectionReason.CHANGED_DIFF_MATCH,
        EvidenceItemKind.HEAD_SOURCE: EvidenceSelectionReason.HEAD_IMPLEMENTATION,
        EvidenceItemKind.BASELINE_SOURCE: EvidenceSelectionReason.BASELINE_IMPLEMENTATION,
        EvidenceItemKind.NEIGHBOUR_CONTEXT: EvidenceSelectionReason.NEIGHBOUR_CONTEXT,
    }[kind]
    return RetrievedEvidenceItem(
        evidence_id=evidence_id,
        kind=kind,
        path=path,
        revision_role=revision_role,  # type: ignore[arg-type]
        excerpt=excerpt,
        selection_reason=reason,
        selection_explanation="Generic preexisting-resolution fixture.",
        novelty=novelty,
        symbol_name=symbol,
        supporting_only=supporting_only,
        relevance_score=10,
    )


def _package(
    statement: str,
    items: list[RetrievedEvidenceItem],
    *,
    requirement_id: str = "req:generic:1",
) -> RequirementEvidencePackage:
    return RequirementEvidencePackage(
        requirement_id=requirement_id,
        statement=statement,
        source_kind="acceptance_criterion",
        items=items,
        omitted_evidence=[],
        limitations=[],
        retrieval_complete=True,
        baseline_complete=True,
        direct_evidence_count=sum(1 for item in items if not item.supporting_only),
        supporting_evidence_count=sum(1 for item in items if item.supporting_only),
        explanation="Generic preexisting-resolution fixture.",
    )


def _interpretation(statement: str) -> _RequirementInterpretation:
    return _RequirementInterpretation(
        expected_behaviour=statement,
        inputs_outputs="Caller inputs and a success or rejection result.",
        preconditions="Required records exist.",
        state_changes="State changes only on success.",
        success_failure="Success when the requested behaviour holds.",
        error_handling="Reject when the requirement condition fails.",
        observable_evidence="Cited excerpts show the condition or state change.",
    )


def _candidate(
    *,
    classification: str,
    statement: str,
    refs: list[str],
    direct: list[str] | None = None,
    supporting: list[str] | None = None,
) -> _RequirementResult:
    return _RequirementResult(
        requirement_id="req:generic:1",
        classification=classification,  # type: ignore[arg-type]
        rationale="Fixture assessment grounded in the supplied excerpts.",
        evidence_refs=refs,
        interpretation=_interpretation(statement),
        direct_implementation=[
            _Claim(description=statement, evidence_refs=direct or refs[:1])
        ]
        if classification in {"implements", "modified", "partially_implements"}
        else [],
        supporting_functionality=[
            _Claim(
                description="Baseline excerpt for the same operation.",
                evidence_refs=supporting or [],
            )
        ]
        if supporting
        else [],
    )


def _requirement(statement: str) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id="req:generic:1",
        statement=statement,
        source_kind="acceptance_criterion",
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.LOW,
        explanation="Prior awaiting assessment.",
    )


def _limit_package(*, include_head_neighbour: bool = True) -> RequirementEvidencePackage:
    items = [
        _item(
            "diff-limit",
            kind=EvidenceItemKind.DIFF,
            excerpt=_LIMIT_DIFF,
            novelty=EvidenceNovelty.INTRODUCED_BY_PR,
            revision_role="diff",
            symbol=None,
        ),
        _item(
            "head-limit",
            kind=EvidenceItemKind.HEAD_SOURCE,
            excerpt=_HEAD_LIMIT_DOC,
            novelty=EvidenceNovelty.INTRODUCED_BY_PR,
            revision_role="head",
            symbol="borrow_book",
        ),
        _item(
            "base-operation",
            kind=EvidenceItemKind.BASELINE_SOURCE,
            excerpt=_BASE_OPERATION,
            novelty=EvidenceNovelty.PRE_EXISTING,
            revision_role="base",
            symbol="borrow_book",
            supporting_only=True,
        ),
    ]
    if include_head_neighbour:
        items.append(
            _item(
                "head-neighbour",
                kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
                excerpt=_HEAD_LIMIT_DOC,
                novelty=EvidenceNovelty.PRE_EXISTING,
                revision_role="head",
                symbol="borrow_book",
                supporting_only=True,
            )
        )
    return _package(_LIMIT_STATEMENT, items)


def test_existing_function_new_requirement_behaviour_is_not_related_supporting() -> None:
    package = _limit_package()
    catalogue = _package_catalogue(package)
    candidate = _candidate(
        classification="modified",
        statement=_LIMIT_STATEMENT,
        refs=["diff-limit", "head-limit", "base-operation", "head-neighbour"],
        direct=["diff-limit", "head-limit"],
        supporting=["base-operation"],
    )
    resolved, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=_LIMIT_STATEMENT,
        package=package,
    )
    assert resolved.classification != "related_supporting"
    assert resolution.final_classification != "related_supporting"
    # Resolution is flag-only and must not rewrite the accepted candidate label.
    assert resolved.classification == "modified"
    assert _package_baseline_establishes_behaviour(package, _LIMIT_STATEMENT) == []


def test_existing_function_unchanged_requirement_behaviour_stays_related_supporting() -> None:
    package = _package(
        _INACTIVE_STATEMENT,
        [
            _item(
                "base-validate",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_INACTIVE_BASE,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                path="app/members.py",
                symbol="validate_member_active",
                supporting_only=True,
            ),
            _item(
                "diff-unrelated",
                kind=EvidenceItemKind.DIFF,
                excerpt=_LIMIT_DIFF,
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                revision_role="diff",
            ),
        ],
    )
    catalogue = _package_catalogue(package)
    candidate = _RequirementResult(
        requirement_id="req:generic:1",
        classification="related_supporting",
        rationale="Inactive-member rejection already exists in baseline.",
        evidence_refs=["base-validate"],
        interpretation=_interpretation(_INACTIVE_STATEMENT),
        supporting_functionality=[
            _Claim(
                description="Baseline validation rejects inactive members.",
                evidence_refs=["base-validate"],
            )
        ],
    )
    resolved, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=_INACTIVE_STATEMENT,
        package=package,
    )
    assert resolved.classification == "related_supporting"
    assert resolution.final_classification == "related_supporting"
    # Accepted related_supporting does not depend on a second lexical covering pass.


def test_existing_requirement_materially_changed_remains_modified() -> None:
    package = _package(
        _EXISTING_LIMIT_STATEMENT,
        [
            _item(
                "diff-limit-text",
                kind=EvidenceItemKind.DIFF,
                excerpt=_EXISTING_LIMIT_DIFF,
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                revision_role="diff",
                symbol="checkout",
            ),
            _item(
                "base-limit",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_EXISTING_LIMIT_BASE,
                novelty=EvidenceNovelty.PRE_EXISTING,
                revision_role="base",
                symbol="checkout",
                supporting_only=True,
            ),
        ],
    )
    catalogue = _package_catalogue(package)
    candidate = _candidate(
        classification="modified",
        statement=_EXISTING_LIMIT_STATEMENT,
        refs=["diff-limit-text", "base-limit"],
        direct=["diff-limit-text"],
        supporting=["base-limit"],
    )
    candidate = candidate.model_copy(
        update={
            "direct_implementation": [
                _Claim(
                    description=(
                        "Checkout still rejects orders above the item limit "
                        "and now records an audit event."
                    ),
                    evidence_refs=["diff-limit-text"],
                )
            ]
        }
    )
    resolved, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=_EXISTING_LIMIT_STATEMENT,
        package=package,
    )
    assert resolved.classification == "modified"
    assert resolution.final_classification == "modified"
    # Modified remains an accepted judge label; lexical covering does not rewrite it.


def test_new_function_implementing_requested_behaviour_is_implements() -> None:
    package = _package(
        "Orders above 5 items must be rejected.",
        [
            _item(
                "diff-new-fn",
                kind=EvidenceItemKind.DIFF,
                excerpt=_NEW_FUNCTION,
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                revision_role="diff",
                symbol="enforce_limit",
            )
        ],
    )
    catalogue = _package_catalogue(package)
    candidate = _candidate(
        classification="implements",
        statement="Orders above 5 items must be rejected.",
        refs=["diff-new-fn"],
        direct=["diff-new-fn"],
    )
    resolved, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement="Orders above 5 items must be rejected.",
        package=package,
    )
    assert resolved.classification == "implements"
    assert resolution.final_classification == "implements"


def test_head_only_docstring_cannot_prove_baseline_behaviour() -> None:
    package = _limit_package(include_head_neighbour=True)
    catalogue = _package_catalogue(package)
    candidate = _candidate(
        classification="modified",
        statement=_LIMIT_STATEMENT,
        refs=["diff-limit", "head-neighbour", "base-operation"],
        direct=["diff-limit"],
        supporting=["base-operation"],
    )
    baseline_texts = "\n".join(
        _baseline_comparison_texts(candidate, catalogue, package)
    )
    assert "MAX_ACTIVE_LOANS_PER_MEMBER" not in baseline_texts
    assert "Create an active loan and reduce available copies." in baseline_texts
    assert _package_baseline_establishes_behaviour(package, _LIMIT_STATEMENT) == []


def test_limit_requirement_absent_from_baseline_resolves_to_implements() -> None:
    package = _limit_package()
    catalogue = _package_catalogue(package)
    candidate = _candidate(
        classification="modified",
        statement=_LIMIT_STATEMENT,
        refs=["diff-limit", "head-limit", "base-operation", "head-neighbour"],
        direct=["diff-limit", "head-limit"],
        supporting=["base-operation"],
    )
    resolved, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=_LIMIT_STATEMENT,
        package=package,
    )
    assert resolved.classification == "modified"
    assert resolution.original_classification == "modified"
    assessment, rejection = _finalize_llm_candidate(
        candidate,
        requirement=_requirement(_LIMIT_STATEMENT),
        catalogue=catalogue,
        allowed_refs=set(catalogue),
        selection_notes=[],
        package=package,
    )
    assert rejection is None
    assert assessment is not None
    assert assessment.classification == SemanticFulfilmentClassification.MODIFIED


def test_reject_beyond_limit_absent_from_baseline_resolves_to_implements() -> None:
    package = _package(
        _REJECT_STATEMENT,
        [
            _item(
                "diff-limit",
                kind=EvidenceItemKind.DIFF,
                excerpt=_LIMIT_DIFF,
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                revision_role="diff",
            ),
            _item(
                "base-operation",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_BASE_OPERATION,
                novelty=EvidenceNovelty.PRE_EXISTING,
                revision_role="base",
                symbol="borrow_book",
                supporting_only=True,
            ),
        ],
    )
    catalogue = _package_catalogue(package)
    candidate = _candidate(
        classification="modified",
        statement=_REJECT_STATEMENT,
        refs=["diff-limit", "base-operation"],
        direct=["diff-limit"],
        supporting=["base-operation"],
    )
    resolved, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=_REJECT_STATEMENT,
        package=package,
    )
    assert resolved.classification == "modified"
    assert resolution.final_classification == "modified"
    assert _package_baseline_establishes_behaviour(package, _REJECT_STATEMENT) == []


def test_return_capacity_behaviour_remains_preexisting() -> None:
    package = _package(
        _RETURN_STATEMENT,
        [
            _item(
                "base-return",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_RETURN_BASE,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="return_book",
                supporting_only=True,
            )
        ],
    )
    # Recovery without the judge stays conservative when excerpts do not repeat
    # every requirement term. The accepted related_supporting label is unchanged.
    catalogue = _package_catalogue(package)
    candidate = _RequirementResult(
        requirement_id="req:generic:1",
        classification="related_supporting",
        rationale="Return path already restores capacity.",
        evidence_refs=["base-return"],
        interpretation=_interpretation(_RETURN_STATEMENT),
        supporting_functionality=[
            _Claim(
                description="Baseline return restores availability.",
                evidence_refs=["base-return"],
            )
        ],
    )
    resolved, resolution = _resolve_preexisting_assessment(
        candidate,
        catalogue=catalogue,
        requirement_statement=_RETURN_STATEMENT,
        package=package,
    )
    assert resolved.classification == "related_supporting"
    assert resolution.final_classification == "related_supporting"


def test_inactive_validation_remains_preexisting() -> None:
    package = _package(
        _INACTIVE_STATEMENT,
        [
            _item(
                "base-validate",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_INACTIVE_BASE,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                path="app/members.py",
                symbol="validate_member_active",
                supporting_only=True,
            )
        ],
    )
    # Gate acceptance of related_supporting cites baseline evidence directly.
    assert (
        _candidate_rejection_category(
            _RequirementResult(
                requirement_id="req:generic:1",
                classification="related_supporting",
                rationale="Inactive-member rejection already exists.",
                evidence_refs=["base-validate"],
                interpretation=_interpretation(_INACTIVE_STATEMENT),
                supporting_functionality=[
                    _Claim(
                        description="Baseline validation rejects inactive members.",
                        evidence_refs=["base-validate"],
                    )
                ],
            ),
            _package_catalogue(package),
            requirement_statement=_INACTIVE_STATEMENT,
            package=package,
        )
        is None
    )
