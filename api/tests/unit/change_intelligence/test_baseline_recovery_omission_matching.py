"""E3.4 / E3.7 — baseline-recovery omission matching.

Focused coverage for ``_omission_blocks_baseline_items`` / recovery:
shared path alone must not block; baseline/neighbour twins of a selected
covering symbol+path must not block; exact evidence-id conflicts and
ambiguous notes remain fail-closed; recovery stays ``related_supporting``.
"""

from __future__ import annotations

from app.change_intelligence.analysis.scope_assessment_utils import (
    _omission_blocks_baseline_items,
    _package_baseline_establishes_behaviour,
)
from app.change_intelligence.analysis.scope_baseline_recovery import (
    _recover_related_supporting_from_baseline,
)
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

_RETURN_EXCERPT = (
    "def return_book(\n"
    "    conn: sqlite3.Connection,\n"
    "    loan_id: int,\n"
    "    *,\n"
    "    returned_on: date | None = None,\n"
    ") -> dict[str, Any]:\n"
    '    """Return a borrowed book, completing the loan.\n\n'
    "    Increases available copies by one and marks the loan as returned.\n"
    '    """\n'
    "    loan = get_loan(conn, loan_id)\n"
    "    adjust_available_copies(conn, loan['book_id'], delta=1)\n"
    "    conn.execute('UPDATE loans SET status = ?, returned_at = ? WHERE id = ?',\n"
    "                 ('returned', returned_on, loan_id))\n"
)

_VALIDATE_EXCERPT = (
    "def validate_member_active(\n"
    "    conn: sqlite3.Connection,\n"
    "    member_id: int,\n"
    ") -> dict[str, Any]:\n"
    '    """Confirm that a member exists and is active.\n\n'
    "    Raises:\n"
    "        MemberNotFoundError: If the member does not exist.\n"
    "        InactiveMemberError: If the member is inactive.\n"
    '    """\n'
    "    member = get_member(conn, member_id)\n"
    "    if member['status'] != 'active':\n"
    "        raise InactiveMemberError(member_id)\n"
    "    return member\n"
)


def _item(
    evidence_id: str,
    *,
    kind: EvidenceItemKind,
    path: str,
    symbol: str,
    excerpt: str,
    novelty: EvidenceNovelty = EvidenceNovelty.UNCHANGED,
) -> RetrievedEvidenceItem:
    return RetrievedEvidenceItem(
        evidence_id=evidence_id,
        kind=kind,
        path=path,
        revision_role="base",
        excerpt=excerpt,
        selection_reason=(
            EvidenceSelectionReason.BASELINE_IMPLEMENTATION
            if kind == EvidenceItemKind.BASELINE_SOURCE
            else EvidenceSelectionReason.NEIGHBOUR_CONTEXT
        ),
        selection_explanation="E3.4/E3.7 fixture covering evidence.",
        novelty=novelty,
        symbol_name=symbol,
        supporting_only=True,
        relevance_score=10,
    )


def _package(
    *,
    requirement_id: str,
    statement: str,
    items: list[RetrievedEvidenceItem],
    omitted: list[str],
) -> RequirementEvidencePackage:
    return RequirementEvidencePackage(
        requirement_id=requirement_id,
        statement=statement,
        source_kind="acceptance_criterion",
        items=items,
        omitted_evidence=list(omitted),
        limitations=[],
        retrieval_complete=False,
        baseline_complete=True,
        direct_evidence_count=0,
        supporting_evidence_count=len(items),
        explanation="E3.4/E3.7 omission-matching fixture.",
    )


def _ie_assessment(requirement_id: str, statement: str) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id=requirement_id,
        statement=statement,
        source_kind="acceptance_criterion",
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.LOW,
        explanation="Deterministic prior awaiting baseline recovery.",
        assessment_method="deterministic",
    )


def _omit(
    *,
    requirement_id: str,
    kind: str,
    path: str,
    symbol: str,
    evidence_id: str | None = None,
) -> str:
    parts = [
        f"requirement={requirement_id}",
        f"type={kind}",
        f"path={path}",
        f"symbol={symbol}",
    ]
    if evidence_id is not None:
        parts.append(f"evidence_id={evidence_id}")
    parts.append("omission=kind_budget (limit=6)")
    return "; ".join(parts)


def test_unrelated_loans_neighbour_does_not_block_return_book() -> None:
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:3"
    statement = "Returning a book should restore borrowing capacity."
    covering = _item(
        "reqev-return-book",
        kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
        path="app/loans.py",
        symbol="return_book",
        excerpt=_RETURN_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[covering],
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="neighbour_context",
                path="app/loans.py",
                symbol="list_active_loans",
            )
        ],
    )
    assert _omission_blocks_baseline_items(package, [covering]) is False
    established = _package_baseline_establishes_behaviour(package, statement)
    assert [item.symbol_name for item in established] == ["return_book"]
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(requirement_id, statement), package=package
    )
    assert recovered is not None
    assert (
        recovered.classification
        == SemanticFulfilmentClassification.RELATED_SUPPORTING
    )


def test_unrelated_members_neighbour_does_not_block_validate_member_active() -> None:
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:4"
    statement = "Inactive members must not borrow books."
    covering = _item(
        "reqev-validate-member",
        kind=EvidenceItemKind.BASELINE_SOURCE,
        path="app/members.py",
        symbol="validate_member_active",
        excerpt=_VALIDATE_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[covering],
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="neighbour_context",
                path="app/members.py",
                symbol="list_members",
            )
        ],
    )
    assert _omission_blocks_baseline_items(package, [covering]) is False
    established = _package_baseline_establishes_behaviour(package, statement)
    assert [item.symbol_name for item in established] == ["validate_member_active"]
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(requirement_id, statement), package=package
    )
    assert recovered is not None
    assert (
        recovered.classification
        == SemanticFulfilmentClassification.RELATED_SUPPORTING
    )


def test_return_book_baseline_twin_omit_does_not_block_selected_neighbour() -> None:
    """E3.7: omitted baseline twin of selected neighbour covering must not block."""
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:4"
    statement = "Inactive members must not borrow books."
    selected_neighbour = _item(
        "reqev-return-neighbour",
        kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
        path="app/loans.py",
        symbol="return_book",
        excerpt=_RETURN_EXCERPT,
    )
    validate = _item(
        "reqev-validate-member",
        kind=EvidenceItemKind.BASELINE_SOURCE,
        path="app/members.py",
        symbol="validate_member_active",
        excerpt=_VALIDATE_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[selected_neighbour, validate],
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="baseline_source",
                path="app/loans.py",
                symbol="return_book",
            )
        ],
    )
    covering = [selected_neighbour, validate]
    assert _omission_blocks_baseline_items(package, covering) is False
    established = _package_baseline_establishes_behaviour(package, statement)
    assert "validate_member_active" in [item.symbol_name for item in established]
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(requirement_id, statement), package=package
    )
    assert recovered is not None
    assert (
        recovered.classification
        == SemanticFulfilmentClassification.RELATED_SUPPORTING
    )


def test_omitted_symbol_without_selected_covering_twin_still_blocks() -> None:
    """Exact-symbol omit blocks when no selected covering twin remains at that path."""
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:4"
    statement = "Inactive members must not borrow books."
    covering = _item(
        "reqev-validate-member",
        kind=EvidenceItemKind.BASELINE_SOURCE,
        path="app/members.py",
        symbol="validate_member_active",
        excerpt=_VALIDATE_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[covering],
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="baseline_source",
                # Same symbol name, different path → not a selected twin.
                path="app/legacy_members.py",
                symbol="validate_member_active",
            )
        ],
    )
    assert _omission_blocks_baseline_items(package, [covering]) is True
    assert _package_baseline_establishes_behaviour(package, statement) == []
    assert (
        _recover_related_supporting_from_baseline(
            _ie_assessment(requirement_id, statement), package=package
        )
        is None
    )


def test_exact_evidence_id_omission_still_blocks_recovery() -> None:
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:3"
    statement = "Returning a book should restore borrowing capacity."
    covering = _item(
        "reqev-return-book",
        kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
        path="app/loans.py",
        symbol="return_book",
        excerpt=_RETURN_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[covering],
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="neighbour_context",
                path="app/loans.py",
                symbol="other_helper",
                evidence_id="reqev-return-book",
            )
        ],
    )
    assert _omission_blocks_baseline_items(package, [covering]) is True
    assert _package_baseline_establishes_behaviour(package, statement) == []
    assert (
        _recover_related_supporting_from_baseline(
            _ie_assessment(requirement_id, statement), package=package
        )
        is None
    )


def test_different_symbol_same_path_does_not_block() -> None:
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:3"
    statement = "Returning a book should restore borrowing capacity."
    covering = _item(
        "reqev-return-book",
        kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
        path="app/loans.py",
        symbol="return_book",
        excerpt=_RETURN_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[covering],
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="neighbour_context",
                path="app/loans.py",
                symbol="get_loan",
            )
        ],
    )
    assert _omission_blocks_baseline_items(package, [covering]) is False
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(requirement_id, statement), package=package
    )
    assert recovered is not None
    assert (
        recovered.classification
        == SemanticFulfilmentClassification.RELATED_SUPPORTING
    )


def test_ambiguous_omission_identity_remains_fail_closed() -> None:
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:3"
    statement = "Returning a book should restore borrowing capacity."
    covering = _item(
        "reqev-return-book",
        kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
        path="app/loans.py",
        symbol="return_book",
        excerpt=_RETURN_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[covering],
        omitted=[
            "baseline neighbour context was omitted under package budget; "
            "identity of dropped fragment is unknown"
        ],
    )
    assert _omission_blocks_baseline_items(package, [covering]) is True
    assert _package_baseline_establishes_behaviour(package, statement) == []
    assert (
        _recover_related_supporting_from_baseline(
            _ie_assessment(requirement_id, statement), package=package
        )
        is None
    )


def test_ac4_validate_member_active_recovers_related_supporting_with_return_twin_omit() -> None:
    """AC4 live-shaped package: VMA + return_book neighbour; baseline twin omitted."""
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:4"
    statement = "Inactive members must not borrow books."
    items = [
        _item(
            "reqev-return-neighbour",
            kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
            path="app/loans.py",
            symbol="return_book",
            excerpt=_RETURN_EXCERPT,
        ),
        _item(
            "reqev-validate-baseline",
            kind=EvidenceItemKind.BASELINE_SOURCE,
            path="app/members.py",
            symbol="validate_member_active",
            excerpt=_VALIDATE_EXCERPT,
        ),
        _item(
            "reqev-validate-neighbour",
            kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
            path="app/members.py",
            symbol="validate_member_active",
            excerpt=_VALIDATE_EXCERPT,
        ),
    ]
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=items,
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="baseline_source",
                path="app/loans.py",
                symbol="return_book",
            )
        ],
    )
    established = _package_baseline_establishes_behaviour(package, statement)
    assert any(item.symbol_name == "validate_member_active" for item in established)
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(requirement_id, statement), package=package
    )
    assert recovered is not None
    assert (
        recovered.classification
        == SemanticFulfilmentClassification.RELATED_SUPPORTING
    )
    assert recovered.assessment_method == "deterministic"


def test_recovery_still_returns_only_related_supporting() -> None:
    requirement_id = "req:ac:team2:task:enforce-member-borrowing-limits:3"
    statement = "Returning a book should restore borrowing capacity."
    covering = _item(
        "reqev-return-book",
        kind=EvidenceItemKind.NEIGHBOUR_CONTEXT,
        path="app/loans.py",
        symbol="return_book",
        excerpt=_RETURN_EXCERPT,
    )
    package = _package(
        requirement_id=requirement_id,
        statement=statement,
        items=[covering],
        omitted=[
            _omit(
                requirement_id=requirement_id,
                kind="baseline_source",
                path="app/loans.py",
                symbol="return_book",
            )
        ],
    )
    recovered = _recover_related_supporting_from_baseline(
        _ie_assessment(requirement_id, statement), package=package
    )
    assert recovered is not None
    assert (
        recovered.classification
        == SemanticFulfilmentClassification.RELATED_SUPPORTING
    )
    assert recovered.classification not in {
        SemanticFulfilmentClassification.IMPLEMENTS,
        SemanticFulfilmentClassification.MODIFIED,
        SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
        SemanticFulfilmentClassification.NOT_IMPLEMENTED,
    }
