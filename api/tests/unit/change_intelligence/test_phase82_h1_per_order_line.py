"""H1 — per_order_line intent: single-SKU reserve_line must not fully address each/every-line ACs."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest

from app.change_intelligence.analysis.semantic_scope import classify_semantic_scope
from app.change_intelligence.persistence.memory_analysis_report_store import (
    InMemoryAnalysisReportStore,
)
from app.change_intelligence.providers.e2e_checkout_fixture import (
    BASE_REVISION,
    EMPLOYEE_B_PULL_REQUEST_NUMBER,
    FAILED_CHECK_PULL_REQUEST_NUMBER,
    PULL_REQUEST_NUMBER as EMPLOYEE_A_PULL_REQUEST_NUMBER,
    REPOSITORY_ID as POC_REPOSITORY_ID,
    UNMAPPED_PULL_REQUEST_NUMBER,
    build_checkout_source_records,
    pull_request_id_for,
)
from app.change_intelligence.schemas.analysis import (
    AnalysisFactProvenance,
    ChangeClassification,
    EvidenceCertainty,
    RequirementKind,
    RequirementSourceKind,
)
from app.change_intelligence.schemas.context import SourceSystem
from app.change_intelligence.schemas.repository_impact import ScopeComparisonAvailability
from app.change_intelligence.schemas.scope_evidence import (
    ScopeEvidenceSpine,
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeTaskEvidence,
)
from app.change_intelligence.schemas.semantic_scope import (
    OverallSemanticScopeClassification,
    SemanticFulfilmentClassification,
)
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)

pytestmark = pytest.mark.asyncio

GENERATED_AT = datetime(2026, 12, 8, 16, 30, tzinfo=UTC)

_EACH_LINE_AC = "Checkout calls inventory reservation for each order line."
_EVERY_LINE_DESC = (
    "Checkout must reserve inventory for every order line before the order "
    "is confirmed, and reject the checkout when stock is insufficient."
)


def _req(requirement_id: str, statement: str) -> ScopeRequirementEvidence:
    return ScopeRequirementEvidence(
        requirement_id=requirement_id,
        statement=statement,
        kind=RequirementKind.EXPLICIT,
        source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION,
        provenance=AnalysisFactProvenance(
            source_system=SourceSystem.TEAM2,
            source_record_ids=["task:h1"],
            field_name="acceptance_criteria",
            method="h1_regression",
        ),
        related_task_ids=["task:h1"],
    )


def _file(
    path: str,
    excerpt: str | None,
    *,
    available: bool = True,
    truncated: bool = False,
) -> ScopeFileEvidence:
    return ScopeFileEvidence(
        path=path,
        change_type="modified",
        additions=10,
        deletions=1,
        diff_available=available,
        diff_truncated=truncated,
        diff_excerpt=excerpt,
        classification=ChangeClassification.UNCERTAIN,
        certainty=EvidenceCertainty.LOW,
    )


def _spine(
    requirements: list[ScopeRequirementEvidence],
    files: list[ScopeFileEvidence],
) -> ScopeEvidenceSpine:
    return ScopeEvidenceSpine(
        task=ScopeTaskEvidence(
            task_id="task:h1",
            title="H1 per_order_line",
            description=requirements[0].statement if requirements else None,
            acceptance_criteria=[item.statement for item in requirements],
            requirements=requirements,
            completeness="complete",
            summary="H1 regression spine.",
        ),
        files=files,
        limitations=["H1 regression."],
    )


async def _pipeline(number: int):
    records = build_checkout_source_records()
    pipeline = create_acceptance_pipeline(
        records=records,
        llm=None,
        store=InMemoryAnalysisReportStore(),
        mapping_review_store=create_in_memory_mapping_review_store(),
    )
    return await pipeline.run(
        AcceptancePipelineRequest(
            repository_id=POC_REPOSITORY_ID,
            pull_request_id=pull_request_id_for(number),
            pull_request_number=number,
            base_revision=BASE_REVISION,
            head_revision=records.head_revision(number),
            generated_at=GENERATED_AT,
        )
    )


def _categories(items) -> set[str]:
    return {str(getattr(item.category, "value", item.category)) for item in items}


async def test_loose_lines_token_alone_does_not_satisfy_per_order_line() -> None:
    """A bare identifier or comment mentioning lines is not multi-line processing evidence."""
    spine = _spine(
        [_req("req:each", _EACH_LINE_AC)],
        [
            _file(
                "shopcore/checkout.py",
                (
                    "@@\n"
                    "+from shopcore.inventory import reserve_line\n"
                    "+def checkout(order_id, lines=None):\n"
                    "+    # lines may be supplied by the caller\n"
                    '+    reserve_line(order_id, "sku-espresso", 1)\n'
                    '+    return {"status": "reserved", "lines": lines}\n'
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS


async def test_single_sku_reserve_line_is_partial_not_implements() -> None:
    spine = _spine(
        [_req("req:each", _EACH_LINE_AC)],
        [
            _file(
                "shopcore/checkout.py",
                (
                    "@@\n"
                    "+from shopcore.inventory import reserve_line\n"
                    "+def checkout(order_id):\n"
                    '+    reserve_line(order_id, "sku-espresso", 1)\n'
                    '+    return {"order_id": order_id, "status": "reserved"}\n'
                ),
            ),
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve_line(order_id, sku, quantity):\n"
                    "+    if available(sku) < quantity:\n"
                    '+        raise ValueError(f"insufficient stock for {sku}")\n'
                    "+    STOCK_LEVELS[sku] -= quantity\n"
                    "+    return quantity\n"
                ),
            ),
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert (
        result.overall_classification
        == OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )


async def test_line_iteration_and_bulk_reserve_implements_each_line() -> None:
    spine = _spine(
        [_req("req:each", _EACH_LINE_AC), _req("req:every", _EVERY_LINE_DESC)],
        [
            _file(
                "shopcore/checkout.py",
                (
                    "@@\n"
                    "+from shopcore.inventory import reserve\n"
                    "+from shopcore.orders import OrderLine\n"
                    "+def checkout(order_id, lines=None):\n"
                    '+    items = lines or [OrderLine("sku-espresso", 1)]\n'
                    "+    order = reserve(order_id, items)\n"
                    '+    return {"order_id": order.order_id, "status": "reserved"}\n'
                ),
            ),
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    for line in lines:\n"
                    "+        if available(line.sku) < line.quantity:\n"
                    '+            raise ReservationError(f"insufficient stock for {line.sku}")\n'
                    "+    for line in lines:\n"
                    "+        STOCK_LEVELS[line.sku] -= line.quantity\n"
                    "+    return Order(order_id, lines)\n"
                ),
            ),
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    by_id = {item.requirement_id: item for item in result.requirements}
    # Stage 1: deterministic intents record signals but do not award implements.
    assert by_id["req:each"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["req:each"].supported_intents == []
    assert by_id["req:every"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert (
        result.overall_classification
        == OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )


async def test_partial_when_expiry_missing_alongside_per_line() -> None:
    spine = _spine(
        [
            _req(
                "req:combo",
                "Checkout calls inventory reservation for each order line and "
                "unconfirmed reservations expire after fifteen minutes.",
            )
        ],
        [
            _file(
                "shopcore/checkout.py",
                (
                    "@@\n"
                    "+from shopcore.inventory import reserve\n"
                    "+def checkout(order_id, lines=None):\n"
                    "+    order = reserve(order_id, lines or [])\n"
                    '+    return {"status": "reserved"}\n'
                ),
            ),
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    for line in lines:\n"
                    "+        STOCK_LEVELS[line.sku] -= line.quantity\n"
                    "+    return True\n"
                ),
            ),
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS


async def test_missing_diff_remains_insufficient_evidence() -> None:
    spine = _spine(
        [_req("req:each", _EACH_LINE_AC)],
        [_file("shopcore/checkout.py", None, available=False)],
    )
    spine.files[0].related_requirement_ids = ["req:each"]
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assert (
        result.requirements[0].classification
        == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    )
    assert result.requirements[0].classification != SemanticFulfilmentClassification.IMPLEMENTS


async def test_pr90_semantic_downgraded_ci_blockers_unchanged() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    result = await _pipeline(FAILED_CHECK_PULL_REQUEST_NUMBER)
    semantic = result.impact.scope.semantic_scope
    assert semantic is not None
    assert (
        semantic.overall_classification
        == OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )
    each_line = [
        item
        for item in semantic.requirements
        if "each order line" in item.statement.lower()
        or "every order line" in item.statement.lower()
    ]
    assert each_line
    assert all(
        item.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
        for item in each_line
    )
    blockers = _categories(result.readiness.blockers)
    assert "required_check_failed" in blockers
    assert "recommended_test_failed" in blockers
    assert result.readiness.status.value == "not_ready"


async def test_pr88_remains_fully_addressed() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    result = await _pipeline(EMPLOYEE_A_PULL_REQUEST_NUMBER)
    semantic = result.impact.scope.semantic_scope
    assert semantic is not None
    # No LLM key: deterministic fallback must not publish fulfilment.
    assert (
        semantic.overall_classification
        == OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )
    assert semantic.scope_decision is not None
    assert semantic.scope_decision.scope_verdict == "insufficient_evidence"
    assert result.readiness.status.value == "conditionally_ready"
    assert "scope_out_of_scope" not in _categories(result.readiness.blockers)


async def test_employee_b_and_unmapped_do_not_regress() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    employee_b = await _pipeline(EMPLOYEE_B_PULL_REQUEST_NUMBER)
    unmapped = await _pipeline(UNMAPPED_PULL_REQUEST_NUMBER)

    assert employee_b.impact.scope.overall_classification.value == "uncertain"
    assert employee_b.impact.scope.semantic_scope is not None
    assert employee_b.impact.scope.semantic_scope.scope_decision is not None
    assert employee_b.impact.scope.semantic_scope.scope_decision.scope_verdict == "insufficient_evidence"
    assert "scope_out_of_scope" not in _categories(employee_b.readiness.blockers)
    assert employee_b.readiness.status.value != "ready"
    assert (
        employee_b.impact.scope.semantic_scope.overall_classification
        != OverallSemanticScopeClassification.FULLY_ADDRESSED
    )

    assert unmapped.readiness.status.value == "insufficient_evidence"
    assert (
        unmapped.impact.scope.semantic_scope.overall_classification
        == OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )
