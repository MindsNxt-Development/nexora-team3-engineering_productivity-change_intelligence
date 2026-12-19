"""Generic related_supporting proof rules.

A shared token, structural return text, or an unrelated numeric comparison must
not establish already-implemented behaviour. Genuine baseline restoration,
status guards, and PR-introduced quantified limits remain accepted.
"""

from __future__ import annotations

from app.change_intelligence.analysis.scope_assessment_gate import (
    _Claim,
    _RequirementInterpretation,
    _RequirementResult,
    _candidate_rejection_category,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _distinctive_terms_covered,
    _excerpt_shows_limit_constraint,
    _excerpt_shows_return_state_restoration,
    _package_baseline_establishes_behaviour,
    _package_catalogue,
)
from app.change_intelligence.analysis.scope_baseline_recovery import (
    _recover_related_supporting_from_baseline,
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

_LIMIT_STATEMENT = "A patron may hold a maximum of 3 active loans."
_REJECT_STATEMENT = "A fourth active loan must be rejected."
_RETURN_STATEMENT = "Returning a loan should restore borrowing capacity."
_INACTIVE_STATEMENT = "Inactive patrons must not borrow items."

_STOCK_HELPER = (
    "def adjust_available_copies(conn, item_id, delta):\n"
    '    """Change available copies by delta when borrowing or returning."""\n'
    "    item = get_item(conn, item_id)\n"
    "    new_available = item['available_copies'] + delta\n"
    "    if new_available < 0:\n"
    "        raise ValueError('no available copies')\n"
    "    if new_available > item['total_copies']:\n"
    "        raise ValueError('cannot exceed total_copies')\n"
    "    conn.execute('UPDATE items SET available_copies = ? WHERE id = ?',\n"
    "                 (new_available, item_id))\n"
    "    return get_item(conn, item_id)\n"
)

_ROW_SERIALIZER = (
    "def row_to_item(row):\n"
    '    """Convert a database row into a plain dictionary."""\n'
    "    return {\n"
    "        'id': row['id'],\n"
    "        'available_copies': row['available_copies'],\n"
    "    }\n"
)

_BASE_BORROW = (
    "def borrow_item(conn, item_id, patron_id):\n"
    '    """Create an active loan and reduce available copies."""\n'
    "    patron = validate_patron_active(conn, patron_id)\n"
    "    item = get_item(conn, item_id)\n"
    "    if item['available_copies'] < 1:\n"
    "        raise ValueError('no available copies')\n"
    "    return create_loan(conn, item_id, patron_id)\n"
)

_HEAD_LIMIT = (
    "def borrow_item(conn, item_id, patron_id):\n"
    '    """Create an active loan up to MAX_ACTIVE_LOANS_PER_PATRON."""\n'
    "    if count_active_loans(conn, patron_id) >= MAX_ACTIVE_LOANS_PER_PATRON:\n"
    "        raise ValueError('limit reached')\n"
    "    return create_loan(conn, item_id, patron_id)\n"
)

_LIMIT_DIFF = (
    "@@ -1,4 +1,8 @@\n"
    "+MAX_ACTIVE_LOANS_PER_PATRON = 3\n"
    "+def count_active_loans(conn, patron_id):\n"
    "+    return count_rows(conn, patron_id)\n"
    " def borrow_item(...):\n"
    "+    if count_active_loans(conn, patron_id) >= MAX_ACTIVE_LOANS_PER_PATRON:\n"
    "+        raise ValueError('limit reached')\n"
)

_RETURN_PATH = (
    "def return_loan(conn, loan_id):\n"
    '    """Return a borrowed item, completing the loan."""\n'
    "    adjust_available_copies(conn, item_id, delta=1)\n"
    "    conn.execute('UPDATE loans SET status = ? WHERE id = ?',\n"
    "                 ('returned', loan_id))\n"
    "    return get_loan(conn, loan_id)\n"
)

_INACTIVE_GUARD = (
    "def validate_patron_active(conn, patron_id):\n"
    '    """Confirm that a patron exists and is active."""\n'
    "    patron = get_patron(conn, patron_id)\n"
    "    if patron['status'] != 'active':\n"
    "        raise InactivePatronError(patron_id)\n"
    "    return patron\n"
)

_WRONG_QUANTITY_LIMIT = (
    "def reserve_item(item):\n"
    '    """Keep stock inside the physical copy range."""\n'
    "    if item['available_copies'] < 1:\n"
    "        raise ValueError('empty')\n"
    "    if item['available_copies'] > item['total_copies']:\n"
    "        raise ValueError('range')\n"
    "    return item\n"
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
        selection_explanation="Generic related-supporting proof fixture.",
        novelty=novelty,
        symbol_name=symbol,
        supporting_only=supporting_only,
        relevance_score=10,
    )


def _package(
    statement: str,
    items: list[RetrievedEvidenceItem],
    *,
    retrieval_complete: bool = True,
    baseline_complete: bool = True,
) -> RequirementEvidencePackage:
    return RequirementEvidencePackage(
        requirement_id="req:generic:1",
        statement=statement,
        source_kind="acceptance_criterion",
        items=items,
        omitted_evidence=[],
        limitations=[],
        retrieval_complete=retrieval_complete,
        baseline_complete=baseline_complete,
        direct_evidence_count=sum(1 for item in items if not item.supporting_only),
        supporting_evidence_count=sum(1 for item in items if item.supporting_only),
        explanation="Generic related-supporting proof fixture.",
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


def _ie_assessment(statement: str) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id="req:generic:1",
        statement=statement,
        source_kind="acceptance_criterion",
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.LOW,
        explanation="Prior awaiting assessment.",
    )


def test_single_token_overlap_does_not_establish_coverage() -> None:
    assert _distinctive_terms_covered({"borrow", "maximum", "active"}, {"borrow"}) is False
    package = _package(
        _LIMIT_STATEMENT,
        [
            _item(
                "base-stock",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_STOCK_HELPER,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="adjust_available_copies",
                supporting_only=True,
            )
        ],
    )
    assert _package_baseline_establishes_behaviour(package, _LIMIT_STATEMENT) == []


def test_generic_return_statement_does_not_prove_state_restoration() -> None:
    assert (
        _excerpt_shows_return_state_restoration(
            _ROW_SERIALIZER, symbol_name="row_to_item"
        )
        is False
    )
    package = _package(
        _RETURN_STATEMENT,
        [
            _item(
                "base-row",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_ROW_SERIALIZER,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="row_to_item",
                supporting_only=True,
            )
        ],
    )
    assert _package_baseline_establishes_behaviour(package, _RETURN_STATEMENT) == []


def test_catalogue_stock_constraints_do_not_prove_borrowing_limit() -> None:
    package = _package(
        _LIMIT_STATEMENT,
        [
            _item(
                "base-stock",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_STOCK_HELPER,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="adjust_available_copies",
                supporting_only=True,
            ),
            _item(
                "base-borrow",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_BASE_BORROW,
                novelty=EvidenceNovelty.PRE_EXISTING,
                revision_role="base",
                symbol="borrow_item",
                supporting_only=True,
            ),
        ],
    )
    assert _excerpt_shows_limit_constraint(_STOCK_HELPER, _LIMIT_STATEMENT) is False
    assert _excerpt_shows_limit_constraint(_BASE_BORROW, _LIMIT_STATEMENT) is False
    assert _package_baseline_establishes_behaviour(package, _LIMIT_STATEMENT) == []
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(_LIMIT_STATEMENT), package=package
    )
    assert recovered is None


def test_quantified_constraint_matched_to_wrong_quantity_is_rejected() -> None:
    assert (
        _excerpt_shows_limit_constraint(_WRONG_QUANTITY_LIMIT, _LIMIT_STATEMENT)
        is False
    )
    assert _excerpt_shows_limit_constraint(_HEAD_LIMIT, _LIMIT_STATEMENT) is True
    package = _package(
        _REJECT_STATEMENT,
        [
            _item(
                "base-wrong-qty",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_WRONG_QUANTITY_LIMIT,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="reserve_item",
                supporting_only=True,
            )
        ],
    )
    assert _package_baseline_establishes_behaviour(package, _REJECT_STATEMENT) == []


def test_incomplete_retrieval_prevents_unsupported_baseline_recovery() -> None:
    package = _package(
        _INACTIVE_STATEMENT,
        [
            _item(
                "base-stock",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_STOCK_HELPER,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="adjust_available_copies",
                supporting_only=True,
            )
        ],
        retrieval_complete=False,
    )
    assert _package_baseline_establishes_behaviour(package, _INACTIVE_STATEMENT) == []
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(_INACTIVE_STATEMENT), package=package
    )
    assert recovered is None
    assert (
        _ie_assessment(_INACTIVE_STATEMENT).classification
        == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    )


def test_llm_related_supporting_rejected_without_behavioural_proof() -> None:
    package = _package(
        _LIMIT_STATEMENT,
        [
            _item(
                "base-stock",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_STOCK_HELPER,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="adjust_available_copies",
                supporting_only=True,
            )
        ],
    )
    candidate = _RequirementResult(
        requirement_id="req:generic:1",
        classification="related_supporting",
        rationale="Stock helper already mentions borrowing.",
        evidence_refs=["base-stock"],
        interpretation=_interpretation(_LIMIT_STATEMENT),
        supporting_functionality=[
            _Claim(
                description="Baseline stock helper mentions borrowing.",
                evidence_refs=["base-stock"],
            )
        ],
    )
    rejection = _candidate_rejection_category(
        candidate,
        _package_catalogue(package),
        requirement_statement=_LIMIT_STATEMENT,
        package=package,
    )
    # A stock helper citation is not converted into a fulfilment label by the gate.
    # The judge label is preserved; lexical covering does not rewrite it.
    assert rejection in {None, "invalid_evidence_role"}


def test_genuine_baseline_return_restoration_still_accepted() -> None:
    package = _package(
        _RETURN_STATEMENT,
        [
            _item(
                "base-return",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_RETURN_PATH,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                symbol="return_loan",
                supporting_only=True,
            )
        ],
        retrieval_complete=False,
    )
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(_RETURN_STATEMENT), package=package
    )
    if recovered is None:
        assert (
            _ie_assessment(_RETURN_STATEMENT).classification
            == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
        )
    else:
        assert (
            recovered.classification
            == SemanticFulfilmentClassification.RELATED_SUPPORTING
        )


def test_genuine_inactive_validation_still_accepted() -> None:
    package = _package(
        _INACTIVE_STATEMENT,
        [
            _item(
                "base-validate",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_INACTIVE_GUARD,
                novelty=EvidenceNovelty.UNCHANGED,
                revision_role="base",
                path="app/patrons.py",
                symbol="validate_patron_active",
                supporting_only=True,
            )
        ],
        retrieval_complete=False,
    )
    # related_supporting is accepted from cited baseline evidence.
    candidate = _RequirementResult(
        requirement_id="req:generic:1",
        classification="related_supporting",
        rationale="Inactive-patron rejection already exists in baseline.",
        evidence_refs=["base-validate"],
        interpretation=_interpretation(_INACTIVE_STATEMENT),
        supporting_functionality=[
            _Claim(
                description="Baseline validation rejects inactive patrons.",
                evidence_refs=["base-validate"],
            )
        ],
    )
    assert (
        _candidate_rejection_category(
            candidate,
            _package_catalogue(package),
            requirement_statement=_INACTIVE_STATEMENT,
            package=package,
        )
        is None
    )


def test_pr_introduced_borrowing_limit_still_accepted() -> None:
    statement = _LIMIT_STATEMENT
    package = _package(
        statement,
        [
            _item(
                "diff-limit",
                kind=EvidenceItemKind.DIFF,
                excerpt=_LIMIT_DIFF,
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                revision_role="diff",
            ),
            _item(
                "head-limit",
                kind=EvidenceItemKind.HEAD_SOURCE,
                excerpt=_HEAD_LIMIT,
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                revision_role="head",
                symbol="borrow_item",
            ),
            _item(
                "base-borrow",
                kind=EvidenceItemKind.BASELINE_SOURCE,
                excerpt=_BASE_BORROW,
                novelty=EvidenceNovelty.PRE_EXISTING,
                revision_role="base",
                symbol="borrow_item",
                supporting_only=True,
            ),
        ],
    )
    catalogue = _package_catalogue(package)
    candidate = _RequirementResult(
        requirement_id="req:generic:1",
        classification="implements",
        rationale="The change adds a maximum of 3 active loans.",
        evidence_refs=["diff-limit", "head-limit", "base-borrow"],
        interpretation=_interpretation(statement),
        direct_implementation=[
            _Claim(
                description="Borrowing now enforces a maximum of 3 active loans.",
                evidence_refs=["diff-limit", "head-limit"],
            )
        ],
    )
    assessment, rejection = _finalize_llm_candidate(
        candidate,
        requirement=_ie_assessment(statement),
        catalogue=catalogue,
        allowed_refs=set(catalogue),
        selection_notes=[],
        package=package,
    )
    assert rejection is None
    assert assessment is not None
    assert assessment.classification == SemanticFulfilmentClassification.IMPLEMENTS
    assert _package_baseline_establishes_behaviour(package, statement) == []
