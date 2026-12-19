"""Phase 8.2 — cart/product availability semantic intents and file bucketing."""

from __future__ import annotations

import pytest

from app.change_intelligence.analysis.semantic_scope import (
    classify_semantic_scope,
    derive_semantic_file_scope_groups,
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
    RequirementSemanticAssessment,
    SemanticFulfilmentClassification,
)

pytestmark = pytest.mark.asyncio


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
            source_record_ids=["task:availability"],
            field_name=source.value,
            method="availability_fixture",
        ),
        related_task_ids=["task:availability"],
    )


def _file(path: str, excerpt: str | None) -> ScopeFileEvidence:
    return ScopeFileEvidence(
        path=path,
        change_type="modified",
        additions=20,
        deletions=2,
        diff_available=excerpt is not None,
        diff_truncated=False,
        diff_excerpt=excerpt,
        classification=ChangeClassification.UNCERTAIN,
        certainty=EvidenceCertainty.LOW,
        related_requirement_ids=[],
        requirement_link_basis="none",
    )


_SCHEMA_AVAILABILITY_DIFF = """\
@@
+AvailabilityStatus = Literal[
+    "available",
+    "inactive",
+    "out_of_stock",
+    "insufficient_stock",
+]
+
+class CartItemResponse(BaseModel):
+    product_is_active: bool
+    quantity_available: int
+    is_available: bool
+    availability_status: AvailabilityStatus
+
+class CartResponse(BaseModel):
+    items: list[CartItemResponse]
+    has_unavailable_items: bool
+
+    @classmethod
+    def from_cart(cls, cart: Cart) -> "CartResponse":
+        items: list[CartItemResponse] = []
+        for item in cart.items:
+            product_is_active = bool(product.is_active) if product is not None else False
+            quantity_available = product.inventory.quantity_available if product else 0
+            availability_status = _availability_status(
+                product_is_active=product_is_active,
+                quantity=item.quantity,
+                quantity_available=quantity_available,
+            )
+            items.append(
+                CartItemResponse(
+                    quantity=item.quantity,
+                    product_is_active=product_is_active,
+                    quantity_available=quantity_available,
+                    is_available=availability_status == "available",
+                    availability_status=availability_status,
+                )
+            )
+        return cls(
+            items=items,
+            has_unavailable_items=any(not item.is_available for item in items),
+        )
+
+def _availability_status(*, product_is_active: bool, quantity: int, quantity_available: int):
+    if not product_is_active:
+        return "inactive"
+    if quantity_available <= 0:
+        return "out_of_stock"
+    if quantity_available < quantity:
+        return "insufficient_stock"
+    return "available"
"""

_SERVICE_RESPONSE_DIFF = """\
@@
+def to_cart_response(self, cart: Cart) -> CartResponse:
+    return CartResponse.from_cart(cart)
"""

_UNIT_TEST_DIFF = """\
@@
+def test_available_item_reports_available(db_session, sample_product):
+    response = service.to_cart_response(cart)
+    assert response.has_unavailable_items is False
+    assert item.availability_status == "available"
+
+def test_deactivated_product_reports_inactive(db_session, sample_product):
+    assert item.availability_status == "inactive"
+    assert response.has_unavailable_items is True
+
+def test_zero_stock_after_add_reports_out_of_stock(db_session, sample_product):
+    assert item.availability_status == "out_of_stock"
+
+def test_reduced_stock_reports_insufficient_stock(db_session, sample_product):
+    assert item.availability_status == "insufficient_stock"
"""

_INTEGRATION_TEST_DIFF = """\
@@
+def test_deactivated_product_shows_inactive_on_get(client):
+    body = fetched.json()
+    assert body["has_unavailable_items"] is True
+    assert body["items"][0]["availability_status"] == "inactive"
+
+def test_inventory_drop_shows_out_of_stock_or_insufficient(client):
+    assert oos["items"][0]["availability_status"] == "out_of_stock"
+    assert low["items"][0]["availability_status"] == "insufficient_stock"
"""

_WISHLIST_DIFF = """\
@@
+def add_to_wishlist(user_id, product_id):
+    return wishlist_repo.insert(user_id, product_id)
+
+def list_wishlist(user_id):
+    return wishlist_repo.list_for_user(user_id)
"""


def _availability_spine(
    requirements: list[ScopeRequirementEvidence],
    *,
    include_tests: bool = True,
    include_schema: bool = True,
) -> ScopeEvidenceSpine:
    files: list[ScopeFileEvidence] = []
    if include_schema:
        files.append(_file("app/schemas/cart.py", _SCHEMA_AVAILABILITY_DIFF))
        files.append(_file("app/services/cart_service.py", _SERVICE_RESPONSE_DIFF))
    if include_tests:
        files.append(_file("tests/unit/test_cart_service.py", _UNIT_TEST_DIFF))
        files.append(_file("tests/integration/test_cart_flow.py", _INTEGRATION_TEST_DIFF))
    return ScopeEvidenceSpine(
        task=ScopeTaskEvidence(
            task_id="task:availability",
            title="Improve Cart Management and Product Availability",
            description=requirements[0].statement if requirements else None,
            acceptance_criteria=[
                item.statement
                for item in requirements
                if item.source_kind == RequirementSourceKind.ACCEPTANCE_CRITERION
            ],
            requirements=requirements,
            completeness="complete",
            summary="Availability semantic fixtures.",
        ),
        files=files,
        symbols=[],
        dependencies=[],
        limitations=["Availability fixture spine."],
    )


def _classify(spine: ScopeEvidenceSpine):
    return classify_semantic_scope(spine, availability=ScopeComparisonAvailability.AVAILABLE)


def _by_id(result):
    return {item.requirement_id: item for item in result.requirements}


async def test_availability_status_reporting_recognized() -> None:
    spine = _availability_spine(
        [
            _req(
                "ac:view",
                "Customers can view the availability status of each product in their cart.",
            )
        ],
        include_tests=False,
    )
    assessment = _classify(spine).requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []
    assert assessment.assessment_method == "deterministic"
    assert any("LLM assessment" in item for item in assessment.limitations)


async def test_inactive_and_unavailable_detection_recognized() -> None:
    spine = _availability_spine(
        [
            _req(
                "ac:inactive",
                "Products that become inactive or unavailable are clearly identified.",
            )
        ],
        include_tests=False,
    )
    assessment = _classify(spine).requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []


async def test_availability_tests_use_assertions_not_filenames() -> None:
    spine = _availability_spine(
        [
            _req(
                "ac:tests",
                "Unit and integration tests cover product availability detection and cart availability behaviour.",
            )
        ]
    )
    assessment = _classify(spine).requirements[0]
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS

    # Filename-only change must not count as availability test coverage.
    name_only = _availability_spine(
        [
            _req(
                "ac:tests-name",
                "Unit and integration tests cover product availability detection and cart availability behaviour.",
            )
        ],
        include_schema=False,
        include_tests=False,
    )
    name_only.files = [
        _file(
            "tests/unit/test_cart_availability_helpers.py",
            "@@\n+def test_helper_smoke():\n+    assert True\n",
        )
    ]
    name_only_result = _classify(name_only).requirements[0]
    assert name_only_result.classification != SemanticFulfilmentClassification.IMPLEMENTS


async def test_missing_cart_total_recalculation_not_implemented() -> None:
    spine = _availability_spine(
        [
            _req(
                "ac:totals",
                "Cart totals are recalculated correctly when product availability changes.",
            )
        ]
    )
    assessment = _classify(spine).requirements[0]
    # Deterministic fallback no longer publishes not_implemented.
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS


async def test_missing_inventory_qty_enforcement_not_implemented() -> None:
    spine = _availability_spine(
        [
            _req(
                "ac:qty",
                "Quantity updates are validated against current available inventory.",
            )
        ]
    )
    assessment = _classify(spine).requirements[0]
    # Deterministic fallback no longer publishes not_implemented or intent labels.
    assert assessment.classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert assessment.supported_intents == []


async def test_title_implements_does_not_override_ac_file_buckets() -> None:
    requirements = [
        _req(
            "title:1",
            "Improve Cart Management and Product Availability",
            source=RequirementSourceKind.TITLE,
        ),
        _req(
            "ac:view",
            "Customers can view the availability status of each product in their cart.",
        ),
        _req(
            "ac:totals",
            "Cart totals are recalculated correctly when product availability changes.",
        ),
    ]
    spine = _availability_spine(requirements)
    result = _classify(spine)
    by_id = _by_id(result)
    # Acceptance criteria are authoritative; a title row is not assessed beside them.
    assert "title:1" not in by_id
    assert by_id["ac:view"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["ac:totals"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE

    # Simulate a title row that lists every changed path (LLM-style over-attribution).
    title = RequirementSemanticAssessment(
        requirement_id="title:1",
        statement="Improve Cart Management and Product Availability",
        source_kind=RequirementSourceKind.TITLE.value,
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.LOW,
        explanation="Title is context only.",
    ).model_copy(
        update={
            "related_paths": [
                "README.md",
                "app/schemas/cart.py",
                "app/services/cart_service.py",
                "tests/unit/test_cart_service.py",
                "unrelated/wishlist.py",
            ]
        }
    )
    assessments = [
        title,
        by_id["ac:view"],
        by_id["ac:totals"],
    ]
    groups = derive_semantic_file_scope_groups(assessments)
    assert "unrelated/wishlist.py" not in groups["in_scope"]
    assert "README.md" not in groups["in_scope"]
    # Title over-attribution must not place unrelated paths in the in-scope bucket.
    assert "unrelated/wishlist.py" not in groups["in_scope"]
    assert "README.md" not in groups["in_scope"]


async def test_wishlist_changes_remain_out_of_scope_for_availability_task() -> None:
    spine = ScopeEvidenceSpine(
        task=ScopeTaskEvidence(
            task_id="task:availability",
            title="Improve Cart Management and Product Availability",
            description="Introduce product availability awareness in the cart.",
            acceptance_criteria=[
                "Customers can view the availability status of each product in their cart.",
            ],
            requirements=[
                _req(
                    "ac:view",
                    "Customers can view the availability status of each product in their cart.",
                )
            ],
            completeness="complete",
            summary="Wishlist-only change against availability task.",
        ),
        files=[_file("app/api/wishlist.py", _WISHLIST_DIFF)],
        limitations=["Wishlist fixture."],
    )
    result = _classify(spine)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    assert assessment.classification in {
        SemanticFulfilmentClassification.UNRELATED,
        SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
    }
    groups = derive_semantic_file_scope_groups(result.requirements)
    assert "app/api/wishlist.py" not in groups["in_scope"]


async def test_keyword_overlap_alone_does_not_make_files_in_scope() -> None:
    spine = ScopeEvidenceSpine(
        task=ScopeTaskEvidence(
            task_id="task:availability",
            title="Improve Cart Management and Product Availability",
            description="Availability awareness for cart products.",
            acceptance_criteria=[
                "Customers can view the availability status of each product in their cart.",
            ],
            requirements=[
                _req(
                    "ac:view",
                    "Customers can view the availability status of each product in their cart.",
                )
            ],
            completeness="complete",
            summary="Keyword-only overlap fixture.",
        ),
        files=[
            _file(
                "docs/availability_notes.md",
                (
                    "@@\n"
                    "+# Product availability status notes\n"
                    "+Customers can view the availability status of each product in their cart.\n"
                    "+Inactive and unavailable products should be identified.\n"
                ),
            )
        ],
        limitations=["Keyword fixture."],
    )
    result = _classify(spine)
    assessment = result.requirements[0]
    assert assessment.classification != SemanticFulfilmentClassification.IMPLEMENTS
    groups = derive_semantic_file_scope_groups(result.requirements)
    assert "docs/availability_notes.md" not in groups["in_scope"]


async def test_mixed_ac_signals_yield_partial_file_bucket() -> None:
    assessments = [
        RequirementSemanticAssessment(
            requirement_id="title:1",
            statement="Improve Cart Management and Product Availability",
            source_kind=RequirementSourceKind.TITLE.value,
            classification=SemanticFulfilmentClassification.IMPLEMENTS,
            certainty=EvidenceCertainty.MEDIUM,
            explanation="Title-level implements over-attributing files.",
            related_paths=["app/schemas/cart.py", "README.md", "app/api/wishlist.py"],
            supported_intents=["report product availability status"],
        ),
        RequirementSemanticAssessment(
            requirement_id="ac:view",
            statement="Customers can view the availability status of each product in their cart.",
            source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION.value,
            classification=SemanticFulfilmentClassification.IMPLEMENTS,
            certainty=EvidenceCertainty.MEDIUM,
            explanation="Availability status present.",
            related_paths=["app/schemas/cart.py"],
            supported_intents=["report product availability status"],
        ),
        RequirementSemanticAssessment(
            requirement_id="ac:totals",
            statement="Cart totals are recalculated correctly when product availability changes.",
            source_kind=RequirementSourceKind.ACCEPTANCE_CRITERION.value,
            classification=SemanticFulfilmentClassification.NOT_IMPLEMENTED,
            certainty=EvidenceCertainty.LOW,
            explanation="No recalculation evidence.",
            related_paths=["app/schemas/cart.py", "app/services/cart_service.py"],
            unsupported_intents=["recalculate cart totals when availability changes"],
        ),
    ]
    groups = derive_semantic_file_scope_groups(assessments)
    assert "README.md" not in groups["in_scope"]
    assert "app/api/wishlist.py" not in groups["in_scope"]
    assert "app/schemas/cart.py" in groups["partially_in_scope"]
    assert "app/services/cart_service.py" in groups["out_of_scope"]
    # Title-only paths stay omitted rather than forced into a bucket.
    assert "README.md" not in groups["out_of_scope"]
    assert "app/api/wishlist.py" not in groups["out_of_scope"]


async def test_availability_bundle_is_partially_addressed() -> None:
    spine = _availability_spine(
        [
            _req(
                "title:1",
                "Improve Cart Management and Product Availability",
                source=RequirementSourceKind.TITLE,
            ),
            _req(
                "ac:view",
                "Customers can view the availability status of each product in their cart.",
            ),
            _req(
                "ac:inactive",
                "Products that become inactive or unavailable are clearly identified.",
            ),
            _req(
                "ac:indicate",
                "Customers receive an indication when a cart item is no longer available for purchase.",
            ),
            _req(
                "ac:totals",
                "Cart totals are recalculated correctly when product availability changes.",
            ),
            _req(
                "ac:qty",
                "Quantity updates are validated against current available inventory.",
            ),
            _req(
                "ac:tests",
                "Unit and integration tests cover product availability detection and cart availability behaviour.",
            ),
        ]
    )
    result = _classify(spine)
    by_id = _by_id(result)
    assert by_id["ac:view"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["ac:inactive"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["ac:indicate"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["ac:totals"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["ac:qty"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["ac:tests"].classification == SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
    assert by_id["ac:tests"].supported_intents == []
    # Without LLM-positive fulfilment, overall cannot be partially_addressed from intents.
    assert result.overall_classification in {
        OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE,
        OverallSemanticScopeClassification.UNSUPPORTED,
        OverallSemanticScopeClassification.AMBIGUOUS,
    }
