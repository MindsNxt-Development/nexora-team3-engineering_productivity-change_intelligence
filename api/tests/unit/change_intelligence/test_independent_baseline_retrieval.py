"""Independent baseline retrieval, inspection states, and evidence precision."""

from __future__ import annotations

from pathlib import Path

from app.change_intelligence.analysis.baseline_candidate_selection import (
    MAX_BASELINE_CANDIDATE_FILES,
    select_baseline_candidate_paths,
)
from app.change_intelligence.analysis.repository_intelligence import (
    build_repository_intelligence,
)
from app.change_intelligence.analysis.requirement_evidence_retrieval import (
    build_requirement_evidence_packages,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _package_baseline_establishes_behaviour,
)
from app.change_intelligence.analysis.scope_validation_llm import (
    _finalize_requirement_assessment,
)
from app.change_intelligence.services.poc_dashboard import (
    _evidence_items_for_requirement,
)
from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    ChangeClassification,
    EvidenceCertainty,
    RequirementKind,
    RequirementSourceKind,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.change_intelligence.schemas.repository_snapshot import InventoryCompleteness
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
    RequirementEvidencePackage,
    RetrievedEvidenceItem,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeTaskEvidence,
)
from app.change_intelligence.schemas.semantic_scope import (
    RequirementSemanticAssessment,
    SemanticFulfilmentClassification,
)

_LIMIT = "A patron may hold a maximum of 3 active loans."
_REJECT = "A fourth active loan must be rejected."
_RETURN = "Returning a loan should restore borrowing capacity."
_INACTIVE = "Inactive patrons must not borrow items."

_CATALOGUE_DIFF = (
    "@@ -1,4 +1,8 @@\n"
    " def search_titles(query):\n"
    "+    needle = query.strip().lower()\n"
    "+    return [row for row in TITLES if needle in row['title'].lower()]\n"
    "     return list(TITLES)\n"
)
_CATALOGUE_BASE = (
    "TITLES = []\n"
    "def search_titles(query):\n"
    "    return list(TITLES)\n"
    "def adjust_available_copies(item, delta):\n"
    "    new_available = item['available_copies'] + delta\n"
    "    if new_available < 0:\n"
    "        raise ValueError('no available copies')\n"
    "    return item\n"
)
_CATALOGUE_HEAD = (
    "TITLES = []\n"
    "def search_titles(query):\n"
    "    needle = query.strip().lower()\n"
    "    return [row for row in TITLES if needle in row['title'].lower()]\n"
    "def adjust_available_copies(item, delta):\n"
    "    new_available = item['available_copies'] + delta\n"
    "    if new_available < 0:\n"
    "        raise ValueError('no available copies')\n"
    "    return item\n"
)
_CIRCULATION = (
    "def borrow_item(conn, item_id, patron_id):\n"
    '    """Create an active loan and reduce available copies."""\n'
    "    validate_patron_active(conn, patron_id)\n"
    "    return create_loan(conn, item_id, patron_id)\n"
    "\n"
    "def return_item(conn, loan_id):\n"
    '    """Mark a loan returned and restore availability."""\n'
    "    loan = get_loan(conn, loan_id)\n"
    "    conn.execute('UPDATE loans SET status = ? WHERE id = ?',\n"
    "                 ('returned', loan_id))\n"
    "    adjust_available_copies(loan['item_id'], delta=1)\n"
    "    return get_loan(conn, loan_id)\n"
)
_PATRONS = (
    "def validate_patron_active(conn, patron_id):\n"
    '    """Confirm that a patron exists and is active."""\n'
    "    patron = get_patron(conn, patron_id)\n"
    "    if patron['status'] != 'active':\n"
    "        raise InactivePatronError(patron_id)\n"
    "    return patron\n"
)

_INVENTORY = [
    "app/catalogue.py",
    "app/circulation.py",
    "app/patrons.py",
    "app/store.py",
    "tests/test_catalogue.py",
    "README.md",
]


def _req(requirement_id: str, statement: str) -> ScopeRequirementEvidence:
    return ScopeRequirementEvidence(
        requirement_id=requirement_id,
        statement=statement,
        kind=RequirementKind.EXPLICIT,
        source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION,
        provenance=AnalysisFactProvenance(
            source_system=SourceSystem.TEAM2,
            source_record_ids=["task:generic"],
            field_name="acceptance_criterion",
            method="fixture",
        ),
        related_task_ids=["task:generic"],
    )


def _file(path: str, excerpt: str) -> ScopeFileEvidence:
    return ScopeFileEvidence(
        path=path,
        change_type="modified",
        additions=3,
        deletions=0,
        diff_available=True,
        diff_truncated=False,
        diff_excerpt=excerpt,
        classification=ChangeClassification.UNCERTAIN,
        certainty=EvidenceCertainty.LOW,
    )


def _task(requirements: list[ScopeRequirementEvidence]) -> ScopeTaskEvidence:
    return ScopeTaskEvidence(
        task_id="task:generic",
        title="Generic circulation rules",
        description=requirements[0].statement,
        acceptance_criteria=[item.statement for item in requirements],
        requirements=requirements,
        completeness="complete",
        summary="Generic fixture task.",
    )


def _changed_files() -> list[ScopeFileEvidence]:
    return [
        _file("app/catalogue.py", _CATALOGUE_DIFF),
        _file(
            "tests/test_catalogue.py",
            "@@\n+def test_search_titles():\n+    assert search_titles('a') == []\n",
        ),
    ]


def _packages(
    *,
    include_baseline_modules: bool,
    inventory_paths: list[str] | None = None,
):
    requirements = [
        _req("ac:limit", _LIMIT),
        _req("ac:reject", _REJECT),
        _req("ac:return", _RETURN),
        _req("ac:inactive", _INACTIVE),
    ]
    base = {
        "app/catalogue.py": _CATALOGUE_BASE,
        "tests/test_catalogue.py": "def test_search_titles():\n    assert True\n",
    }
    head = {
        "app/catalogue.py": _CATALOGUE_HEAD,
        "tests/test_catalogue.py": (
            "def test_search_titles():\n    assert search_titles('a') == []\n"
        ),
    }
    if include_baseline_modules:
        base["app/circulation.py"] = _CIRCULATION
        head["app/circulation.py"] = _CIRCULATION
        base["app/patrons.py"] = _PATRONS
        head["app/patrons.py"] = _PATRONS
        base["app/store.py"] = "def connect():\n    return None\n"
        head["app/store.py"] = "def connect():\n    return None\n"
    paths = inventory_paths if inventory_paths is not None else _INVENTORY
    return build_requirement_evidence_packages(
        task=_task(requirements),
        files=_changed_files(),
        symbols=[],
        dependencies=[],
        base_content=base,
        head_content=head,
        repository_intelligence=build_repository_intelligence(
            paths,
            inventory_completeness=InventoryCompleteness.COMPLETE,
        ),
        inventory_paths=paths,
        inventory_completeness=InventoryCompleteness.COMPLETE.value,
    )


def _prior(statement: str, requirement_id: str) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id=requirement_id,
        statement=statement,
        source_kind="acceptance_criterion",
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.LOW,
        explanation="Deterministic fallback retained insufficient evidence.",
    )


def test_baseline_selection_is_bounded_and_not_filename_only() -> None:
    inventory = [
        "app/catalogue.py",
        "app/circulation.py",
        "svc/alpha.py",
        "svc/beta.py",
        *[f"lib/mod_{index}.py" for index in range(20)],
        "tests/test_catalogue.py",
        "README.md",
    ]
    selection = select_baseline_candidate_paths(
        inventory_paths=inventory,
        already_selected=["app/catalogue.py", "tests/test_catalogue.py"],
        requirement_statements=[_LIMIT, _RETURN],
        changed_paths=["app/catalogue.py"],
        max_files=MAX_BASELINE_CANDIDATE_FILES,
    )
    assert len(selection.selected_paths) == MAX_BASELINE_CANDIDATE_FILES
    assert selection.budget_exhausted is True
    assert "app/circulation.py" in selection.selected_paths
    assert "tests/test_catalogue.py" not in selection.selected_paths
    assert "README.md" not in selection.selected_paths
    # Same-package source remains eligible even without requirement keywords.
    assert "app/circulation.py" in selection.eligible_paths


def test_catalogue_helpers_are_not_behavioural_proof() -> None:
    packages = {item.requirement_id: item for item in _packages(include_baseline_modules=True)}
    assert _package_baseline_establishes_behaviour(packages["ac:limit"], _LIMIT) == []
    assert _package_baseline_establishes_behaviour(packages["ac:reject"], _REJECT) == []


def test_complete_baseline_retrieval_recognises_preexisting_and_unrelated() -> None:
    packages = {item.requirement_id: item for item in _packages(include_baseline_modules=True)}
    for package in packages.values():
        assert package.pr_change_inspection_complete is True
        assert package.baseline_candidate_inspection_complete is True
        assert package.retrieval_complete in {True, False}

    limit, _ = _finalize_requirement_assessment(
        _prior(_LIMIT, "ac:limit"),
        llm_assessment=None,
        package=packages["ac:limit"],
    )
    reject, _ = _finalize_requirement_assessment(
        _prior(_REJECT, "ac:reject"),
        llm_assessment=None,
        package=packages["ac:reject"],
    )
    returned, recovered_return = _finalize_requirement_assessment(
        _prior(_RETURN, "ac:return"),
        llm_assessment=None,
        package=packages["ac:return"],
    )
    inactive, recovered_inactive = _finalize_requirement_assessment(
        _prior(_INACTIVE, "ac:inactive"),
        llm_assessment=None,
        package=packages["ac:inactive"],
    )

    assert limit.classification != SemanticFulfilmentClassification.RELATED_SUPPORTING
    assert reject.classification != SemanticFulfilmentClassification.RELATED_SUPPORTING
    assert limit.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert reject.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert returned.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert inactive.classification != SemanticFulfilmentClassification.IMPLEMENTS
    if recovered_return:
        assert returned.classification == SemanticFulfilmentClassification.RELATED_SUPPORTING
    if recovered_inactive:
        assert inactive.classification == SemanticFulfilmentClassification.RELATED_SUPPORTING
    assert packages["ac:limit"].behavioural_covering_found is False


def test_incomplete_baseline_retrieval_stays_insufficient() -> None:
    packages = {
        item.requirement_id: item
        for item in _packages(include_baseline_modules=False)
    }
    for package in packages.values():
        assert package.baseline_candidate_inspection_complete is False
        assessment, recovered = _finalize_requirement_assessment(
            _prior(package.statement, package.requirement_id),
            llm_assessment=None,
            package=package,
        )
        assert recovered is False
        assert (
            assessment.classification
            == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
        )
        assert assessment.classification != SemanticFulfilmentClassification.UNRELATED
        assert any(
            "baseline" in note.lower()
            for note in [*(assessment.missing_evidence or []), *(assessment.limitations or [])]
        )


def test_incomplete_retrieval_keeps_unrelated_when_changed_paths_were_inspected() -> None:
    """True negative: inspected PR changes may stay unrelated.

    Incomplete neighbour/baseline packaging lowers confidence. It must not
    forbid an unrelated label when every changed path was inspected.
    """
    packages = {
        item.requirement_id: item
        for item in _packages(include_baseline_modules=False)
    }
    package = packages["ac:limit"]
    assert package.pr_change_inspection_complete is True
    unrelated = _prior(_LIMIT, "ac:limit").model_copy(
        update={"classification": SemanticFulfilmentClassification.UNRELATED}
    )
    assessment, recovered = _finalize_requirement_assessment(
        unrelated,
        llm_assessment=unrelated,
        package=package,
    )
    assert recovered is False
    assert assessment.classification == SemanticFulfilmentClassification.UNRELATED


def _helper_item() -> RetrievedEvidenceItem:
    return RetrievedEvidenceItem(
        evidence_id="base-stock",
        kind=EvidenceItemKind.BASELINE_SOURCE,
        path="app/catalogue.py",
        revision_role="base",
        excerpt=_CATALOGUE_BASE,
        selection_reason=EvidenceSelectionReason.BASELINE_IMPLEMENTATION,
        selection_explanation="Catalogue helper.",
        novelty=EvidenceNovelty.UNCHANGED,
        symbol_name="adjust_available_copies",
        supporting_only=True,
    )


def _return_item() -> RetrievedEvidenceItem:
    return RetrievedEvidenceItem(
        evidence_id="base-return",
        kind=EvidenceItemKind.BASELINE_SOURCE,
        path="app/circulation.py",
        revision_role="base",
        excerpt=_CIRCULATION,
        selection_reason=EvidenceSelectionReason.BASELINE_IMPLEMENTATION,
        selection_explanation="Return path.",
        novelty=EvidenceNovelty.UNCHANGED,
        symbol_name="return_item",
        supporting_only=True,
    )


def _diff_item() -> RetrievedEvidenceItem:
    return RetrievedEvidenceItem(
        evidence_id="diff-catalogue",
        kind=EvidenceItemKind.DIFF,
        path="app/catalogue.py",
        revision_role="diff",
        excerpt=_CATALOGUE_DIFF,
        selection_reason=EvidenceSelectionReason.CHANGED_DIFF_MATCH,
        selection_explanation="Catalogue diff.",
        novelty=EvidenceNovelty.INTRODUCED_BY_PR,
    )


def test_evidence_presentation_hides_noncovering_helpers() -> None:
    insufficient_package = RequirementEvidencePackage(
        requirement_id="ac:limit",
        statement=_LIMIT,
        source_kind="acceptance_criterion",
        items=[_diff_item(), _helper_item()],
        retrieval_complete=False,
        baseline_complete=True,
        pr_change_inspection_complete=True,
        baseline_candidate_inspection_complete=True,
        behavioural_covering_found=False,
    )
    insufficient = _prior(_LIMIT, "ac:limit")
    shown = _evidence_items_for_requirement(
        insufficient, insufficient_package, {}, []
    )
    symbols = {item.symbol for item in shown}
    excerpts = " ".join(item.excerpt or "" for item in shown)
    assert "adjust_available_copies" not in symbols
    assert "search_titles" in excerpts or any(item.kind == "diff" for item in shown)

    supporting_package = RequirementEvidencePackage(
        requirement_id="ac:return",
        statement=_RETURN,
        source_kind="acceptance_criterion",
        items=[_return_item(), _helper_item()],
        retrieval_complete=True,
        baseline_complete=True,
        behavioural_covering_found=True,
    )
    supporting = _prior(_RETURN, "ac:return").model_copy(
        update={"classification": SemanticFulfilmentClassification.RELATED_SUPPORTING}
    )
    covering_shown = _evidence_items_for_requirement(
        supporting, supporting_package, {}, []
    )
    covering_symbols = {item.symbol for item in covering_shown}
    assert "adjust_available_copies" not in covering_symbols


def test_production_logic_has_no_hardcoded_demo_identifiers() -> None:
    root = Path(__file__).resolve().parents[3] / "app" / "change_intelligence"
    banned = (
        "library-manament",
        "library management",
        "nexora-demo",
        "pr #1",
        "pr #2",
        "app/books.py",
        "app/loans.py",
        "app/members.py",
    )
    scanned = [
        root / "analysis" / "baseline_candidate_selection.py",
        root / "analysis" / "scope_inspection_refinement.py",
        root / "analysis" / "impact_service.py",
        root / "analysis" / "requirement_evidence_packaging.py",
    ]
    for path in scanned:
        text = path.read_text(encoding="utf-8").lower()
        for token in banned:
            assert token not in text, f"{path.name} contains {token}"
