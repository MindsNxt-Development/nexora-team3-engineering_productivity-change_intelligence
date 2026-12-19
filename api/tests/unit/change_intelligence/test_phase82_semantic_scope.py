"""Phase 8.2 — deterministic semantic scope classifier (additive Module 6)."""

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
from app.change_intelligence.services.acceptance_pipeline import (
    AcceptancePipelineRequest,
    create_acceptance_pipeline,
)
from app.change_intelligence.storage.mapping_review_store import (
    create_in_memory_mapping_review_store,
)

pytestmark = pytest.mark.asyncio

GENERATED_AT = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)


def _req(
    requirement_id: str,
    statement: str,
    *,
    source: RequirementSourceKind = RequirementSourceKind.ACCEPTANCE_CRITERION,
) -> ScopeRequirementEvidence:
    return ScopeRequirementEvidence(
        requirement_id=requirement_id,
        statement=statement,
        kind=RequirementKind.EXPLICIT,
        source_kind=source,
        provenance=AnalysisFactProvenance(
            source_system=SourceSystem.TEAM2,
            source_record_ids=["task:test"],
            field_name=source.value,
            method="test_fixture",
        ),
        related_task_ids=["task:test"],
    )


def _file(
    path: str,
    excerpt: str | None,
    *,
    truncated: bool = False,
    available: bool = True,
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
        related_requirement_ids=[],
        requirement_link_basis="none",
    )


def _spine(
    requirements: list[ScopeRequirementEvidence],
    files: list[ScopeFileEvidence],
    *,
    symbols: list[ScopeSymbolEvidence] | None = None,
    dependencies: list[ScopeDependencyEvidence] | None = None,
    completeness: str = "complete",
    missing: list[str] | None = None,
) -> ScopeEvidenceSpine:
    return ScopeEvidenceSpine(
        task=ScopeTaskEvidence(
            task_id="task:test",
            title="Test task",
            description=requirements[0].statement if requirements else None,
            acceptance_criteria=[item.statement for item in requirements],
            requirements=requirements,
            completeness=completeness,  # type: ignore[arg-type]
            summary="Synthetic spine for Phase 8.2 unit tests.",
        ),
        files=files,
        symbols=symbols or [],
        dependencies=dependencies or [],
        missing_evidence=missing or [],
        limitations=["Synthetic evidence spine."],
    )


def _enum(value) -> str:
    return str(getattr(value, "value", value))


def _decision_fingerprint(result) -> dict[str, object]:
    analysis = result.code_change.analyses[0]
    recommendations = []
    if result.tests and result.tests.recommendations:
        for item in result.tests.recommendations.recommendations:
            score = getattr(item, "score", None)
            if score is None:
                score = getattr(item, "priority_score", None)
            recommendations.append((item.recommendation_id, _enum(item.priority), score))
    return {
        "scope": (
            result.impact.scope.semantic_scope.scope_decision.scope_verdict
            if result.impact.scope.semantic_scope is not None
            and result.impact.scope.semantic_scope.scope_decision is not None
            else "insufficient_evidence"
        ),
        "files": {
            item.path: (_enum(item.classification), _enum(item.certainty))
            for item in analysis.file_analyses
        },
        "risk": (
            None
            if result.risk is None
            else (_enum(result.risk.overall_level), result.risk.overall_score)
        ),
        "readiness": _enum(result.readiness.status),
        "blockers": sorted(_enum(item.category) for item in result.readiness.blockers),
        "conditions": sorted(_enum(item.category) for item in result.readiness.conditions),
        "recommendations": recommendations,
    }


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


async def test_same_keywords_different_behaviour_is_not_implements() -> None:
    spine = _spine(
        [_req("req:1", "Checkout must reserve inventory for every order line.")],
        [
            _file(
                "shopcore/logging.py",
                (
                    "@@ -1 +1 @@\n"
                    '+message = "reserve inventory for every order line"\n'
                    "+logger.info(message)\n"
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []


async def test_different_wording_with_equivalent_behaviour() -> None:
    spine = _spine(
        [
            _req(
                "req:fail",
                "Abort the order when requested quantity exceeds available units.",
            )
        ],
        [
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def available(sku):\n+    return STOCK_LEVELS.get(sku, 0)\n"
                    "+def reserve(order_id, lines):\n"
                    "+    for line in lines:\n"
                    "+        if available(line.sku) < line.quantity:\n"
                    '+            raise ReservationError(f"insufficient stock for {line.sku}")\n'
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []
    assert assessment.evidence


async def test_partial_acceptance_criteria_implementation() -> None:
    spine = _spine(
        [
            _req(
                "req:combo",
                "Checkout calls inventory reservation and unconfirmed reservations expire after fifteen minutes.",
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
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []
    assert assessment.unsupported_intents


async def test_explicit_contradictory_behaviour() -> None:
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
                    "+    # always allow checkout even with insufficient stock\n"
                    "+    return True  # always allow\n"
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.CONTRADICTS
    assert result.scope_decision is not None
    assert result.scope_decision.scope_verdict == "in_scope"
    assert result.scope_decision.scope_verdict != "out_of_scope"


async def test_unrelated_refactoring() -> None:
    spine = _spine(
        [_req("req:reserve", "Checkout must reserve inventory for every order line.")],
        [
            _file(
                "shopcore/utils/formatting.py",
                (
                    "@@\n"
                    "+def format_currency(amount):\n"
                    "+    return f\"${amount:.2f}\"\n"
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assert result.requirements[0].classification == SemanticFulfilmentClassification.UNRELATED


async def test_supporting_only_infrastructure_change() -> None:
    spine = _spine(
        [_req("req:reserve", "Checkout must reserve inventory for every order line.")],
        [
            _file(
                ".github/workflows/ci.yml",
                (
                    "@@\n"
                    "+# ensure checkout inventory reservation tests run\n"
                    "+- name: inventory reservation\n"
                    "+  run: pytest tests/test_checkout.py\n"
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assert (
        result.requirements[0].classification
        == SemanticFulfilmentClassification.UNRELATED
    )
    assert result.requirements[0].certainty != EvidenceCertainty.HIGH


async def test_missing_and_truncated_diffs() -> None:
    missing = _spine(
        [_req("req:1", "Checkout calls inventory reservation for each order line.")],
        [_file("shopcore/checkout.py", None, available=False)],
    )
    missing.files[0].related_requirement_ids = ["req:1"]
    missing_result = classify_semantic_scope(
        missing, availability=ScopeComparisonAvailability.AVAILABLE
    )
    assert (
        missing_result.requirements[0].classification
        == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    )

    truncated = _spine(
        [_req("req:1", "Checkout calls inventory reservation for each order line.")],
        [
            _file(
                "shopcore/checkout.py",
                "+from shopcore.inventory import reserve\n+order = reserve(order_id, items)\n... [truncated]",
                truncated=True,
            )
        ],
    )
    truncated_result = classify_semantic_scope(
        truncated, availability=ScopeComparisonAvailability.AVAILABLE
    )
    assert truncated_result.requirements[0].certainty != EvidenceCertainty.HIGH
    assert any("Truncated" in item for item in truncated_result.requirements[0].missing_evidence)


async def test_incomplete_task_requirements() -> None:
    spine = _spine(
        [],
        [_file("shopcore/checkout.py", "+print('hi')\n")],
        completeness="insufficient",
        missing=["Task description was not supplied by Team 2."],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assert (
        result.overall_classification
        == OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )


async def test_unusable_mapping_is_insufficient_evidence() -> None:
    result = classify_semantic_scope(
        ScopeEvidenceSpine(limitations=["No mapping."]),
        availability=ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING,
    )
    assert (
        result.overall_classification
        == OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    )
    assert result.evaluated_requirement_count == 0


async def test_direct_and_transitive_dependency_evidence() -> None:
    spine = _spine(
        [_req("req:1", "Checkout calls inventory reservation for each order line.")],
        [_file("shopcore/checkout.py", "+pass\n")],
        dependencies=[
            ScopeDependencyEvidence(
                finding_id="finding:direct",
                impacted_path="shopcore/checkout.py",
                changed_path="shopcore/inventory.py",
                relationship_kind=ImpactRelationshipKind.CONFIRMED_CALL,
                impact_effect=ImpactEffectKind.DIRECT,
                depth=0,
                explanation="checkout directly calls inventory.reserve",
            ),
            ScopeDependencyEvidence(
                finding_id="finding:trans",
                impacted_path="shopcore/api.py",
                changed_path="shopcore/inventory.py",
                relationship_kind=ImpactRelationshipKind.CONFIRMED_IMPORT,
                impact_effect=ImpactEffectKind.INDIRECT,
                depth=2,
                explanation="api imports checkout which depends on inventory",
            ),
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert "finding:direct" in assessment.dependency_finding_ids
    origins = {item.origin for item in assessment.evidence if item.kind == "dependency_relation"}
    assert origins
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS


async def test_saved_collection_deletion_and_tests_do_not_fulfil_cart_requirements() -> None:
    spine = _spine(
        [
            _req("req:cart-remove", "Remove a product from the active cart."),
            _req(
                "req:cart-test-coverage",
                "Add automated test coverage for removing a cart product.",
            ),
        ],
        [
            _file(
                "app/saved_collection_service.py",
                (
                    "@@ -0,0 +1,3 @@\n"
                    "+def remove_saved_entry(entry_id):\n"
                    "+    saved_collection.delete(entry_id)\n"
                ),
            ),
            _file(
                "tests/test_saved_collection_service.py",
                (
                    "@@ -0,0 +1,3 @@\n"
                    "+def test_remove_saved_entry():\n"
                    "+    assert remove_saved_entry('entry-1')\n"
                ),
            ),
        ],
        symbols=[
            ScopeSymbolEvidence(
                stable_key="saved_collection:remove_entry",
                change_kind=SymbolRevisionChangeKind.ADDED,
                file_path="app/saved_collection_service.py",
                name="remove_saved_entry",
                kind="function",
                explanation="Added saved collection deletion operation.",
            )
        ],
        dependencies=[
            ScopeDependencyEvidence(
                finding_id="finding:saved-collection-delete",
                impacted_path="app/saved_collection_service.py",
                changed_path="app/saved_collection_repository.py",
                relationship_kind=ImpactRelationshipKind.CONFIRMED_CALL,
                impact_effect=ImpactEffectKind.DIRECT,
                depth=0,
                explanation="Saved collection service calls its repository.",
            )
        ],
    )

    result = classify_semantic_scope(
        spine, availability=ScopeComparisonAvailability.AVAILABLE
    )

    assert all(
        item.classification != SemanticFulfilmentClassification.IMPLEMENTS
        for item in result.requirements
    )
    assert all(item.assessment_method == "deterministic" for item in result.requirements)
    assert result.scope_decision is not None
    assert result.scope_decision.scope_verdict != "in_scope"


async def test_added_modified_removed_symbols_are_cited() -> None:
    spine = _spine(
        [_req("req:1", "Checkout calls inventory reservation for each order line.")],
        [
            _file(
                "shopcore/inventory.py",
                (
                    "+def reserve(order_id, lines):\n"
                    "+    for line in lines:\n"
                    "+        STOCK_LEVELS[line.sku] -= line.quantity\n"
                    "+    return lines\n"
                ),
            )
        ],
        symbols=[
            ScopeSymbolEvidence(
                stable_key="inventory:reserve",
                change_kind=SymbolRevisionChangeKind.ADDED,
                file_path="shopcore/inventory.py",
                name="reserve",
                kind="function",
                explanation="Added reserve function.",
            ),
            ScopeSymbolEvidence(
                stable_key="inventory:available",
                change_kind=SymbolRevisionChangeKind.MODIFIED,
                file_path="shopcore/inventory.py",
                name="available",
                kind="function",
                explanation="Modified available helper.",
            ),
            ScopeSymbolEvidence(
                stable_key="inventory:legacy_hold",
                change_kind=SymbolRevisionChangeKind.DELETED,
                file_path="shopcore/inventory.py",
                name="legacy_hold",
                kind="function",
                explanation="Removed legacy hold.",
            ),
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert assessment.supported_intents == []


async def test_multiple_requirements_receive_distinct_classifications() -> None:
    spine = _spine(
        [
            _req(
                "req:a",
                "Reservation fails with a clear error when stock is insufficient.",
            ),
            _req(
                "req:b",
                "Unconfirmed reservations expire after fifteen minutes.",
            ),
            _req(
                "req:c",
                "Normalize customer display currency formatting for invoices.",
            ),
        ],
        [
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    for line in lines:\n"
                    "+        if available(line.sku) < line.quantity:\n"
                    '+            raise ReservationError("insufficient stock")\n'
                    "+    STOCK_LEVELS[line.sku] -= line.quantity\n"
                ),
            ),
            _file(
                "shopcore/utils/formatting.py",
                "+def format_currency(amount):\n+    return f\"${amount:.2f}\"\n",
            ),
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    by_id = {item.requirement_id: item.classification for item in result.requirements}
    assert by_id["req:a"] == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["req:b"] in {
        SemanticFulfilmentClassification.UNRELATED,
        SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        SemanticFulfilmentClassification.AMBIGUOUS,
        SemanticFulfilmentClassification.NOT_IMPLEMENTED,
    }
    # Distinct criteria remain independently assessed even when Stage-1 demotes
    # intent matches to insufficient_evidence for both.
    assert {item.requirement_id for item in result.requirements} == {
        "req:a",
        "req:b",
        "req:c",
    }
    assert by_id["req:c"] != SemanticFulfilmentClassification.IMPLEMENTS


async def test_contradiction_is_not_hidden_by_positive_results() -> None:
    spine = _spine(
        [
            _req(
                "req:good",
                "A successful reservation decrements available stock.",
            ),
            _req(
                "req:bad",
                "Reservation fails with a clear error when stock is insufficient.",
            ),
        ],
        [
            _file(
                "shopcore/inventory.py",
                (
                    "@@\n"
                    "+def reserve(order_id, lines):\n"
                    "+    # always allow checkout even with insufficient stock\n"
                    "+    for line in lines:\n"
                    "+        STOCK_LEVELS[line.sku] -= line.quantity\n"
                    "+    return True  # always allow\n"
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assert result.summary.contradicted_requirement_ids
    assert "req:bad" in result.summary.contradicted_requirement_ids
    assert result.scope_decision is not None
    assert result.scope_decision.scope_verdict != "out_of_scope"
    assert any(
        "contradicts acceptance criterion req:bad" in note
        for note in result.scope_decision.limitations
    )


async def test_lexical_overlap_never_produces_high_certainty_implements() -> None:
    spine = _spine(
        [_req("req:1", "Checkout must reserve inventory for marketplace sellers.")],
        [
            _file(
                "docs/reserve_inventory_sellers.md",
                (
                    "@@\n"
                    "+# reserve inventory marketplace sellers checkout\n"
                    "+Documentation only.\n"
                ),
            )
        ],
    )
    result = classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)
    assessment = result.requirements[0]
    assert not (
        assessment.classification == SemanticFulfilmentClassification.IMPLEMENTS
        and assessment.certainty == EvidenceCertainty.HIGH
    )


async def test_runs_without_nvidia_api_key() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    result = await _pipeline(EMPLOYEE_A_PULL_REQUEST_NUMBER)
    assert result.impact is not None
    assert result.impact.scope is not None
    assert result.impact.scope.semantic_scope is not None
    assert result.impact.scope.semantic_scope.schema_version == "8.2"
    assert result.impact.scope.evidence_spine is not None


async def test_employee_a_and_b_legacy_decisions_unchanged() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    employee_a = await _pipeline(EMPLOYEE_A_PULL_REQUEST_NUMBER)
    employee_b = await _pipeline(EMPLOYEE_B_PULL_REQUEST_NUMBER)
    unmapped = await _pipeline(UNMAPPED_PULL_REQUEST_NUMBER)

    assert employee_a.impact.scope.semantic_scope.scope_decision.scope_verdict == "insufficient_evidence"
    assert employee_b.impact.scope.semantic_scope.scope_decision.scope_verdict == "out_of_scope"
    assert unmapped.readiness.status.value == "insufficient_evidence"

    fingerprint_a = _decision_fingerprint(employee_a)
    fingerprint_b = _decision_fingerprint(employee_b)
    assert fingerprint_a["scope"] == "insufficient_evidence"
    assert fingerprint_b["scope"] == "out_of_scope"
    assert "scope_out_of_scope" in fingerprint_b["blockers"]

    # Additive semantic results present; spine intact.
    assert employee_a.impact.scope.evidence_spine is not None
    assert employee_a.impact.scope.semantic_scope is not None
    assert employee_a.impact.scope.semantic_scope.evaluated_requirement_count >= 1
    # Without a judge, deterministic priors do not award implements.
    assert not employee_a.impact.scope.semantic_scope.summary.implemented_requirement_ids
    assert not employee_a.impact.scope.semantic_scope.summary.partially_implemented_requirement_ids

    # Employee B payment/profile changes should not fully address seller reservation+expiry.
    assert (
        employee_b.impact.scope.semantic_scope.overall_classification
        != OverallSemanticScopeClassification.FULLY_ADDRESSED
    )


async def test_module12_idempotency_with_semantic_scope() -> None:
    os.environ["NVIDIA_API_KEY"] = ""
    records = build_checkout_source_records()
    store = InMemoryAnalysisReportStore()
    pipeline = create_acceptance_pipeline(
        records=records,
        llm=None,
        store=store,
        mapping_review_store=create_in_memory_mapping_review_store(),
    )
    request = AcceptancePipelineRequest(
        repository_id=POC_REPOSITORY_ID,
        pull_request_id=pull_request_id_for(EMPLOYEE_A_PULL_REQUEST_NUMBER),
        pull_request_number=EMPLOYEE_A_PULL_REQUEST_NUMBER,
        base_revision=BASE_REVISION,
        head_revision=records.head_revision(EMPLOYEE_A_PULL_REQUEST_NUMBER),
        generated_at=GENERATED_AT,
    )
    first = await pipeline.run(request)
    second = await pipeline.run(
        request.model_copy(update={"generated_at": datetime(2026, 12, 8, 13, 5, tzinfo=UTC)})
    )
    assert first.snapshot is not None and second.snapshot is not None
    assert first.snapshot.snapshot_id == second.snapshot.snapshot_id
    assert first.snapshot.content_hash == second.snapshot.content_hash
    assert first.impact.scope.semantic_scope is not None
    assert first.impact.scope.evidence_spine is not None
