"""Adversarial validation of the Phase 8.2 semantic scope classifier."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.semantic_scope import classify_semantic_scope
from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    ChangeClassification,
    EvidenceCertainty,
    RequirementKind,
    RequirementSourceKind,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.change_intelligence.schemas.impact import (
    ImpactEffectKind,
    ImpactRelationshipKind,
)
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    SymbolRevisionChangeKind,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeDependencyEvidence,
    ScopeEvidenceSpine,
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeSymbolEvidence,
    ScopeTaskEvidence,
)
from app.change_intelligence.schemas.semantic_scope import (
    OverallSemanticScopeClassification,
    SemanticFulfilmentClassification,
)

pytestmark = pytest.mark.asyncio


def _req(requirement_id: str, statement: str) -> ScopeRequirementEvidence:
    return ScopeRequirementEvidence(
        requirement_id=requirement_id,
        statement=statement,
        kind=RequirementKind.EXPLICIT,
        source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION,
        provenance=AnalysisFactProvenance(
            source_system=SourceSystem.TEAM2,
            source_record_ids=["task:adv"],
            field_name="acceptance_criteria",
            method="adversarial_fixture",
        ),
        related_task_ids=["task:adv"],
    )


def _file(path: str, excerpt: str | None, *, available: bool = True) -> ScopeFileEvidence:
    return ScopeFileEvidence(
        path=path,
        change_type="modified",
        additions=8,
        deletions=1,
        diff_available=available,
        diff_truncated=False,
        diff_excerpt=excerpt,
        classification=ChangeClassification.UNCERTAIN,
        certainty=EvidenceCertainty.LOW,
        related_requirement_ids=[],
        requirement_link_basis="none",
    )


def _spine(
    requirements: list[ScopeRequirementEvidence],
    files: list[ScopeFileEvidence],
    *,
    symbols: list[ScopeSymbolEvidence] | None = None,
    dependencies: list[ScopeDependencyEvidence] | None = None,
) -> ScopeEvidenceSpine:
    return ScopeEvidenceSpine(
        task=ScopeTaskEvidence(
            task_id="task:adv",
            title="Adversarial task",
            description=requirements[0].statement if requirements else None,
            acceptance_criteria=[item.statement for item in requirements],
            requirements=requirements,
            completeness="complete",
            summary="Adversarial semantic-scope fixtures.",
        ),
        files=files,
        symbols=symbols or [],
        dependencies=dependencies or [],
        limitations=["Adversarial fixture spine."],
    )


def _classify(spine: ScopeEvidenceSpine):
    return classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)


async def test_negation_matching_keywords_but_explicit_rejection() -> None:
    """Keywords match the requirement, but production code disables reservation."""
    spine = _spine(
        [_req("req:reserve", "Checkout must reserve inventory for every order line.")],
        [
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    # reservation disabled — do not reserve inventory\n"
                    '+    raise NotImplementedError("reservation disabled")\n'
                    "+    STOCK_LEVELS[line.sku] -= line.quantity  # unreachable\n"
                ),
            )
        ],
    )
    result = _classify(spine)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert assessment.classification in {
        SemanticFulfilmentClassification.CONTRADICTS,
        SemanticFulfilmentClassification.AMBIGUOUS,
        SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
    }
    assert assessment.certainty != EvidenceCertainty.HIGH or (
        assessment.classification == SemanticFulfilmentClassification.CONTRADICTS
    )


async def test_control_flow_behaviour_only_in_unreachable_code() -> None:
    """Required behaviour appears only under if False / disabled branches."""
    spine = _spine(
        [
            _req(
                "req:reject",
                "Reservation fails with a clear error when stock is insufficient.",
            )
        ],
        [
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    if False:\n"
                    "+        if available(line.sku) < line.quantity:\n"
                    '+            raise ReservationError("insufficient stock")\n'
                    "+    return Order(order_id, lines)\n"
                ),
            )
        ],
    )
    result = _classify(spine)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert "reject" not in " ".join(assessment.supported_intents).lower() or (
        assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    )


async def test_partial_implementation_across_acceptance_criteria() -> None:
    spine = _spine(
        [
            _req("req:call", "Checkout calls inventory reservation for each order line."),
            _req(
                "req:expire",
                "Unconfirmed reservations expire after fifteen minutes.",
            ),
        ],
        [
            _file(
                "shopcore/checkout.py",
                (
                    "@@\n"
                    "+from shopcore.inventory import reserve\n"
                    "+def checkout(order_id, lines=None):\n"
                    "+    return reserve(order_id, lines or [])\n"
                ),
            )
        ],
    )
    result = _classify(spine)
    by_id = {item.requirement_id: item for item in result.requirements}
    assert by_id["req:call"].classification == (
        SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    )
    assert by_id["req:call"].supported_intents == []
    assert by_id["req:expire"].classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert result.overall_classification in {
        OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE,
        OverallSemanticScopeClassification.SUPPORTING_ONLY,
        OverallSemanticScopeClassification.AMBIGUOUS,
        OverallSemanticScopeClassification.UNSUPPORTED,
    }
    assert result.overall_classification != OverallSemanticScopeClassification.FULLY_ADDRESSED


async def test_contradiction_ignores_comments_and_test_fixtures() -> None:
    """Production code contradicts; comments/tests that look correct must not override."""
    spine = _spine(
        [
            _req(
                "req:reject",
                "Reservation fails with a clear error when stock is insufficient.",
            )
        ],
        [
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    # raise ReservationError when insufficient stock\n"
                    "+    # if available(line.sku) < line.quantity: raise ReservationError(...)\n"
                    "+    return True  # always allow insufficient stock\n"
                ),
            ),
            _file(
                "tests/test_inventory.py",
                (
                    "@@\n"
                    "+def test_rejects_insufficient_stock():\n"
                    "+    with pytest.raises(ReservationError):\n"
                    '+        reserve("o1", [Line("sku", 99)])\n'
                    '+    raise ReservationError("insufficient stock")\n'
                ),
            ),
        ],
    )
    result = _classify(spine)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.CONTRADICTS
    # Comment/test raise text must not produce implements.
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS


async def test_similar_methods_different_behaviour_are_not_implements() -> None:
    """Same method name, unrelated inputs/outputs/side effects."""
    spine = _spine(
        [_req("req:reserve", "Checkout must reserve inventory for every order line.")],
        [
            _file(
                "shopcore/seating.py",
                (
                    "@@\n"
                    "+def reserve(name, party_size):\n"
                    '+    """Reserve a restaurant table, not inventory stock."""\n'
                    "+    return TableHold(name=name, seats=party_size)\n"
                ),
            )
        ],
        symbols=[
            ScopeSymbolEvidence(
                stable_key="seating:reserve",
                change_kind=SymbolRevisionChangeKind.ADDED,
                file_path="shopcore/seating.py",
                name="reserve",
                kind="function",
                explanation="Added seating reserve helper.",
            )
        ],
    )
    result = _classify(spine)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert assessment.certainty != EvidenceCertainty.HIGH


async def test_certainty_lexical_symbol_dependency_never_high_implements() -> None:
    """Overlap, symbol names, or dependency links alone cannot be high-confidence implements."""
    # Lexical only
    lexical = _classify(
        _spine(
            [_req("req:1", "Checkout must reserve inventory for every order line.")],
            [
                _file(
                    "notes/reserve_inventory.md",
                    "+reserve inventory checkout order line documentation\n",
                )
            ],
        )
    )
    assert not (
        lexical.requirements[0].classification == SemanticFulfilmentClassification.IMPLEMENTS
        and lexical.requirements[0].certainty == EvidenceCertainty.HIGH
    )

    # Symbol name only (no behavioural body)
    symbol_only = _classify(
        _spine(
            [_req("req:1", "Checkout calls inventory reservation for each order line.")],
            [_file("shopcore/inventory.py", "+x = 1\n")],
            symbols=[
                ScopeSymbolEvidence(
                    stable_key="inventory:reserve",
                    change_kind=SymbolRevisionChangeKind.ADDED,
                    file_path="shopcore/inventory.py",
                    name="reserve",
                    kind="function",
                    explanation="Symbol renamed to reserve.",
                )
            ],
        )
    )
    assert symbol_only.requirements[0].certainty != EvidenceCertainty.HIGH
    assert (
        symbol_only.requirements[0].classification
        != SemanticFulfilmentClassification.IMPLEMENTS
    )

    # Dependency only
    dep_only = _classify(
        _spine(
            [_req("req:1", "Checkout calls inventory reservation for each order line.")],
            [_file("shopcore/checkout.py", "+pass\n")],
            dependencies=[
                ScopeDependencyEvidence(
                    finding_id="finding:dep",
                    impacted_path="shopcore/checkout.py",
                    changed_path="shopcore/inventory.py",
                    relationship_kind=ImpactRelationshipKind.CONFIRMED_CALL,
                    impact_effect=ImpactEffectKind.DIRECT,
                    depth=0,
                    explanation="checkout calls inventory.reserve",
                )
            ],
        )
    )
    assert dep_only.requirements[0].certainty != EvidenceCertainty.HIGH
    assert (
        dep_only.requirements[0].classification
        != SemanticFulfilmentClassification.IMPLEMENTS
    )
    # Even combined weak signals without executable behaviour stay below high implements.
    combined = _classify(
        _spine(
            [_req("req:1", "Checkout calls inventory reservation for each order line.")],
            [_file("shopcore/checkout.py", "+# reserve inventory checkout\n+pass\n")],
            symbols=[
                ScopeSymbolEvidence(
                    stable_key="inventory:reserve",
                    change_kind=SymbolRevisionChangeKind.MODIFIED,
                    file_path="shopcore/inventory.py",
                    name="reserve",
                    kind="function",
                    explanation="Modified reserve symbol.",
                )
            ],
            dependencies=[
                ScopeDependencyEvidence(
                    finding_id="finding:dep2",
                    impacted_path="shopcore/checkout.py",
                    changed_path="shopcore/inventory.py",
                    relationship_kind=ImpactRelationshipKind.CONFIRMED_IMPORT,
                    impact_effect=ImpactEffectKind.DIRECT,
                    depth=0,
                    explanation="checkout imports reserve",
                )
            ],
        )
    )
    assert not (
        combined.requirements[0].classification == SemanticFulfilmentClassification.IMPLEMENTS
        and combined.requirements[0].certainty == EvidenceCertainty.HIGH
    )
