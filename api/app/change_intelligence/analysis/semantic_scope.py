"""Phase 8.2 — deterministic semantic scope classifier and fallback.

Uses the Phase 8.1 evidence spine. Stage 2: positive fulfilment is LLM-led
against Phase-2 requirement evidence packages. This module is the conservative,
domain-independent fallback — lexical overlap, filenames, imports, and
dependency edges never produce ``implements`` / ``partially_implements``, and
business-intent catalogues are not used on the primary decision path.
Does not alter Module 5/6 classifications or downstream decisions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.change_intelligence.schemas.analysis import (
    EvidenceCertainty,
    RequirementKind,
    RequirementSourceKind,
)
from app.change_intelligence.schemas.impact import ImpactEffectKind
from app.change_intelligence.schemas.repository_impact import (
    ScopeComparisonAvailability,
    SymbolRevisionChangeKind,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeDependencyEvidence,
    ScopeEvidenceOrigin,
    ScopeEvidenceSpine,
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeSymbolEvidence,
)
from app.change_intelligence.schemas.semantic_scope import (
    OverallSemanticScopeClassification,
    RequirementSemanticAssessment,
    SemanticEvidenceCitation,
    SemanticFulfilmentClassification,
    SemanticScopeAnalysis,
    SemanticScopeSummary,
)

_CONTEXT_ONLY = {
    RequirementSourceKind.ASSIGNMENT.value,
    RequirementSourceKind.PROJECT.value,
    RequirementSourceKind.REPOSITORY_ASSOCIATION.value,
    RequirementSourceKind.DEPENDENCY.value,
}

_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "onto",
    "a",
    "an",
    "of",
    "to",
    "in",
    "on",
    "is",
    "are",
    "be",
    "by",
    "as",
    "or",
    "at",
    "its",
    "when",
    "must",
    "should",
    "each",
    "every",
    "before",
    "after",
    "during",
    "with",
    "without",
}

_INFRA_MARKERS = (
    ".github/",
    "docker",
    "dockerfile",
    "compose",
    "package-lock",
    "yarn.lock",
    "poetry.lock",
    "requirements.txt",
    "pyproject.toml",
    "ci/",
    ".circleci/",
    "makefile",
    "infra/",
    "deploy/",
    "k8s/",
    "helm/",
)

_LIMITATIONS = (
    "Phase 8.2 semantic classifications are additive and do not replace Module 5/6 "
    "lexical scope classifications.",
    "Lexical token/path overlap alone never yields implements or high certainty.",
    "Deterministic fallback is domain-independent and does not award positive "
    "fulfilment; evidence-grounded LLM assessment interprets arbitrary acceptance "
    "criteria against Phase-2 requirement packages.",
    "Semantic analysis inspects available diff excerpts and symbol/dependency "
    "evidence; it does not execute repository code.",
)


@dataclass(frozen=True)
class _Intent:
    key: str
    label: str
    requirement_patterns: tuple[re.Pattern[str], ...]
    evidence_patterns: tuple[re.Pattern[str], ...]
    contradiction_patterns: tuple[re.Pattern[str], ...] = ()
    # When True, behavioural evidence may be taken from test diffs (assertions),
    # not production code alone. Used for test-coverage requirements.
    evidence_from_tests: bool = False
    # When True, only test paths are searched (never production filenames alone).
    tests_only: bool = False


# Domain-independent explicit rejection / disablement signals in comments or code.
# Business-specific catalogues are not used on the primary fulfilment path.
_NEGATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"raise\s+NotImplementedError", re.I),
    re.compile(r"always\s+(allow|accept|succeed)", re.I),
    re.compile(r"never\s+reject", re.I),
    re.compile(r"#\s*always allow", re.I),
    re.compile(r"validation disabled", re.I),
    re.compile(r"do not (validate|normali[sz]e|retry|authenticate)", re.I),
    re.compile(r"\b(feature|check|guard|validation)\s+disabled\b", re.I),
    re.compile(r"\bTODO:\s*implement\b", re.I),
    re.compile(r"\bpass\s+#\s*(not implemented|stub|placeholder)\b", re.I),
)

# Retained for reference only — Stage 2 does not expand this catalogue and does
# not use it on the primary deterministic fulfilment decision path.
_INTENTS: tuple[_Intent, ...] = (
    _Intent(
        key="reserve",
        label="reserve inventory / create reservation",
        requirement_patterns=(
            re.compile(r"\breserv", re.I),
            re.compile(r"\bhold\b.*\b(stock|inventory)", re.I),
        ),
        # Name alone is insufficient: require inventory/stock behavioural context.
        # Do not treat the bare word "inventory" in prose/docstrings as proof.
        evidence_patterns=(
            re.compile(
                r"\bdef\s+reserve\b[\s\S]{0,240}\b(STOCK_LEVELS|available\s*\(|line\.quantity|\.sku\b)",
                re.I,
            ),
            re.compile(r"\breserve\s*\(\s*[^)]*\b(lines|sku|quantity)", re.I),
            re.compile(r"\breserve_line\s*\("),
            re.compile(r"raise\s+ReservationError\b"),
        ),
        contradiction_patterns=_NEGATION_PATTERNS,
    ),
    _Intent(
        key="reject_insufficient",
        label="reject or fail when stock is insufficient",
        requirement_patterns=(
            re.compile(
                r"\b(reject|fail|error|raise|abort).{0,60}\b(insufficient|stock|inventory|available|quantity)",
                re.I,
            ),
            re.compile(r"\binsufficient\b", re.I),
            re.compile(r"\bwhen stock\b", re.I),
            re.compile(r"\bexceeds?\b.{0,40}\bavailable\b", re.I),
            re.compile(r"\bquantity\b.{0,40}\b(exceed|greater|above|over)\b", re.I),
            re.compile(r"\bavailable units\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"raise\s+(?!NotImplementedError)\w*(Error|Exception|Timeout)"),
            re.compile(r"insufficient stock", re.I),
            re.compile(r"available\s*\([^)]*\)\s*<"),
            re.compile(r"if\s+available\s*\("),
        ),
        contradiction_patterns=_NEGATION_PATTERNS,
    ),
    _Intent(
        key="decrement_stock",
        label="decrement available stock on success",
        requirement_patterns=(
            re.compile(r"\bdecrement", re.I),
            re.compile(r"\breduce\b.{0,20}\b(stock|inventory|quantity)", re.I),
            re.compile(r"\bdecrements available stock\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"STOCK_LEVELS\[[^\]]+\]\s*-="),
            re.compile(r"\w+\s*-=\s*(quantity|line\.quantity|amount)", re.I),
            re.compile(r"decrement", re.I),
        ),
    ),
    _Intent(
        key="call_reservation",
        label="checkout calls inventory reservation",
        requirement_patterns=(
            re.compile(r"\bcalls?\b.{0,40}\breserv", re.I),
            re.compile(r"\binventory reservation\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"from\s+[\w.]*inventory[\w.]*\s+import\s+[^\n]*\breserve", re.I),
            re.compile(r"\breserve\s*\(\s*[^)]*\b(lines|order_id|sku|quantity)", re.I),
            re.compile(r"\breserve_line\s*\("),
        ),
        contradiction_patterns=_NEGATION_PATTERNS,
    ),
    # Plurality / collection processing — bare reserve_line(sku, qty) is not enough.
    _Intent(
        key="per_order_line",
        label="process every order line",
        requirement_patterns=(
            re.compile(r"\b(each|every)\b.{0,40}\b(order\s+)?lines?\b", re.I),
            re.compile(r"\bper[- ]lines?\b", re.I),
            re.compile(r"\bfor each\b.{0,20}\bline\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bfor\s+line\s+in\s+lines\b"),
            re.compile(
                r"\bfor\s+\w+\s+in\s+(lines|items|order_lines|order\.lines)\b"
            ),
            # Bulk reservation API that receives the collection (not a single SKU helper).
            re.compile(r"\breserve\s*\(\s*[^)]*\blines\b"),
        ),
    ),
    _Intent(
        key="expire_reservation",
        label="expire unconfirmed reservations on a timer",
        requirement_patterns=(
            re.compile(r"\bexpir", re.I),
            re.compile(r"\bfifteen minutes\b", re.I),
            re.compile(r"\b\d+\s*minutes?\b", re.I),
            re.compile(r"\bttl\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bexpir", re.I),
            re.compile(r"timedelta\s*\(", re.I),
            re.compile(r"\bttl\b", re.I),
            re.compile(r"reserv\w*.{0,40}\b(expir|timeout|ttl)\b", re.I),
        ),
    ),
    _Intent(
        key="seller_inventory",
        label="marketplace seller inventory quantities",
        requirement_patterns=(
            re.compile(r"\bseller\b", re.I),
            re.compile(r"\bmarketplace\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bseller\b", re.I),
            re.compile(r"\bmarketplace\b", re.I),
            re.compile(r"seller_id", re.I),
        ),
    ),
    # Cart / product availability reporting (distinct from reservation enforcement).
    _Intent(
        key="report_availability_status",
        label="report product availability status",
        requirement_patterns=(
            re.compile(r"\bavailability\s+status\b", re.I),
            re.compile(r"\bview\b.{0,60}\bavailability\b", re.I),
            re.compile(r"\breport\b.{0,40}\bavailability\b", re.I),
            re.compile(r"\bavailability\s+awareness\b", re.I),
            re.compile(r"\bproduct\s+availability\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bavailability_status\b"),
            re.compile(r"\bAvailabilityStatus\b"),
            re.compile(r"\bdef\s+_availability_status\b"),
            re.compile(r"\bis_available\s*="),
            re.compile(
                r'["\']available["\']\s*,\s*["\']inactive["\']|'
                r'["\']inactive["\']\s*,\s*["\']out_of_stock["\']',
                re.I,
            ),
        ),
    ),
    _Intent(
        key="identify_inactive_unavailable",
        label="identify inactive or unavailable products",
        requirement_patterns=(
            re.compile(r"\binactive\b", re.I),
            re.compile(r"\bno longer active\b", re.I),
            re.compile(r"\bunavailable\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r'["\']inactive["\']'),
            re.compile(r"\bproduct_is_active\b"),
            re.compile(r"if\s+not\s+product_is_active"),
            re.compile(r"return\s+[\"']inactive[\"']"),
            re.compile(r'["\']out_of_stock["\']'),
            re.compile(r'["\']insufficient_stock["\']'),
        ),
    ),
    _Intent(
        key="detect_stock_unavailability",
        label="detect out-of-stock or insufficient stock",
        requirement_patterns=(
            re.compile(r"\bout[- ]of[- ]stock\b", re.I),
            re.compile(r"\binsufficient[- ]stock\b", re.I),
            re.compile(r"\binsufficient\b.{0,40}\bstock\b", re.I),
            re.compile(r"\bstock\b.{0,40}\b(unavailab|detect|status|report)", re.I),
        ),
        evidence_patterns=(
            re.compile(r'["\']out_of_stock["\']'),
            re.compile(r'["\']insufficient_stock["\']'),
            re.compile(r"quantity_available\s*<=\s*0"),
            re.compile(r"quantity_available\s*<\s*quantity"),
            re.compile(
                r"if\s+quantity_available\s*<=\s*0[\s\S]{0,120}out_of_stock",
                re.I,
            ),
        ),
    ),
    _Intent(
        key="communicate_unavailable_cart",
        label="communicate unavailable cart items",
        requirement_patterns=(
            re.compile(r"\bindication\b.{0,60}\b(unavailab|no longer available)", re.I),
            re.compile(r"\bcommunicate\b.{0,40}\bavailability\b", re.I),
            re.compile(r"\bhas_unavailable\b", re.I),
            re.compile(r"\bcart\b.{0,40}\b(unavailab|no longer available)", re.I),
            re.compile(r"\bno longer available for purchase\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bhas_unavailable_items\b"),
            re.compile(r"any\s*\(\s*not\s+item\.is_available"),
            re.compile(r"has_unavailable_items\s*="),
        ),
    ),
    _Intent(
        key="availability_tests",
        label="unit and integration tests for availability behaviour",
        requirement_patterns=(
            re.compile(
                r"\b(unit|integration)\s+tests?\b.{0,100}\bavailability\b",
                re.I,
            ),
            re.compile(r"\btests?\b.{0,80}\bavailability\b.{0,60}\b(behaviour|behavior|detection)\b", re.I),
            re.compile(r"\bcover\b.{0,40}\bavailability\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"assert\s+.+\bavailability_status\b"),
            re.compile(r"assert\s+.+\bhas_unavailable_items\b"),
            re.compile(r'assert\s+.+\[["\']availability_status["\']\]'),
            re.compile(r'==\s*["\']inactive["\']'),
            re.compile(r'==\s*["\']out_of_stock["\']'),
            re.compile(r'==\s*["\']insufficient_stock["\']'),
            re.compile(r'==\s*["\']available["\']'),
        ),
        evidence_from_tests=True,
        tests_only=True,
    ),
    _Intent(
        key="inventory_qty_enforcement",
        label="enforce quantity against available inventory",
        requirement_patterns=(
            re.compile(
                r"\bquantit(?:y|ies)\b.{0,80}\b(validat|enforc|check|against).{0,40}\b(inventory|stock|available)\b",
                re.I,
            ),
            re.compile(
                r"\b(validat|enforc)\w*\b.{0,60}\bquantit(?:y|ies)\b.{0,40}\b(inventory|stock|available)\b",
                re.I,
            ),
            re.compile(r"\bagainst\b.{0,40}\bavailable\s+inventory\b", re.I),
        ),
        # Enforcement only — reporting insufficient_stock / status literals is not
        # fulfilment. Require reject/raise control flow, not status derivation.
        evidence_patterns=(
            re.compile(
                r"raise\s+\w*(Insufficient|Inventory|Stock|Validation)\w*",
                re.I,
            ),
            re.compile(
                r"if\s+[\w.()]+\s*[<>]=?\s*[\w.]+[\s\S]{0,120}raise\s+\w*(Error|Exception)",
                re.I,
            ),
            re.compile(
                r"\breject\w*\b.{0,40}\b(quantity|stock|inventory)\b",
                re.I,
            ),
        ),
        contradiction_patterns=_NEGATION_PATTERNS,
    ),
    _Intent(
        key="recalculate_cart_totals",
        label="recalculate cart totals when availability changes",
        requirement_patterns=(
            re.compile(r"\brecalculat", re.I),
            re.compile(r"\bcart\s+totals?\b", re.I),
            re.compile(r"\btotals?\b.{0,40}\brecalculat", re.I),
            re.compile(r"\btotals?\b.{0,60}\bavailability\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\brecalculat\w*\s*\(", re.I),
            re.compile(r"\b(cart_)?total\s*=", re.I),
            re.compile(r"\bsubtotal\s*=", re.I),
            re.compile(r"\bsum\s*\(.*\b(price|quantity|line_total)", re.I),
            re.compile(r"\bcompute_\w*total\w*\s*\(", re.I),
            re.compile(r"\bupdate_\w*total\w*\s*\(", re.I),
        ),
    ),
    _Intent(
        key="cart_availability_consistency",
        label="keep cart data consistent when availability changes",
        requirement_patterns=(
            re.compile(r"\bremains?\s+consistent\b", re.I),
            re.compile(r"\bcart\s+data\b.{0,40}\bconsistent\b", re.I),
            re.compile(r"\bconsistenc", re.I),
            re.compile(r"\bavailability\s+changes\b.{0,40}\b(session|cart)\b", re.I),
            re.compile(r"\bduring\s+a\s+shopping\s+session\b", re.I),
        ),
        evidence_patterns=(
            # Dynamic remapping keeps line quantity while refreshing availability.
            re.compile(
                r"availability_status\s*=\s*_availability_status[\s\S]{0,200}\bquantity\s*=\s*item\.quantity",
                re.I,
            ),
            re.compile(
                r"CartItemResponse\([\s\S]{0,300}\bquantity\s*=\s*item\.quantity[\s\S]{0,200}\bavailability_status",
                re.I,
            ),
            re.compile(r"\bfrom_cart\s*\("),
            re.compile(r"\bto_cart_response\s*\("),
            re.compile(r"\bhas_unavailable_items\b"),
        ),
    ),
    # Broader intents derived from common acceptance-criteria language (Phase 8.3).
    _Intent(
        key="validate_input",
        label="validate or normalise input",
        requirement_patterns=(
            # Prefer inventory_qty_enforcement when quantity/inventory validation is meant.
            re.compile(r"\bvalidat(?:e|ion|ing)\b(?![\s\S]{0,80}\b(?:inventory|stock|available inventory)\b)", re.I),
            re.compile(r"\bnormali[sz]e\b", re.I),
            re.compile(r"\bsaniti[sz]e\b", re.I),
            re.compile(r"\bphone\b", re.I),
            re.compile(r"\bemail\b.{0,40}\b(format|valid)", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bdef\s+normali[sz]e_\w+\b"),
            re.compile(r"\bnormali[sz]e_\w+\s*\("),
            re.compile(r"re\.compile\s*\("),
            re.compile(r"raise\s+\w*(Invalid|Validation)\w*"),
            re.compile(r"\bPHONE_PATTERN\b|\bEMAIL_PATTERN\b"),
        ),
        contradiction_patterns=_NEGATION_PATTERNS,
    ),
    _Intent(
        key="retry_transient",
        label="retry transient failures with backoff",
        requirement_patterns=(
            re.compile(r"\bretr(?:y|ies)\b", re.I),
            re.compile(r"\bbackoff\b", re.I),
            re.compile(r"\bmax[_ ]?attempts?\b", re.I),
            re.compile(r"\btransient\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bMAX_ATTEMPTS\b|\bmax_attempts\b"),
            re.compile(r"for\s+attempt\s+in\s+range"),
            re.compile(r"time\.sleep\s*\("),
            re.compile(r"\bBACKOFF\b|\bbackoff\b"),
            re.compile(r"except\s+\w*Timeout"),
        ),
    ),
    _Intent(
        key="timeout_handling",
        label="handle timeouts explicitly",
        requirement_patterns=(
            re.compile(r"\btimeout\b", re.I),
            re.compile(r"\bdeadline\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"timeout\s*="),
            re.compile(r"raise\s+\w*Timeout\w*"),
            re.compile(r"class\s+\w*Timeout\w*"),
            re.compile(r"except\s+\w*Timeout"),
        ),
    ),
    _Intent(
        key="persist_write",
        label="persist or update stored state",
        requirement_patterns=(
            re.compile(r"\bpersist\b", re.I),
            re.compile(r"\bsave\b", re.I),
            re.compile(r"\bwrite\b.{0,30}\b(record|row|database|store)", re.I),
            re.compile(r"\bupdate\b.{0,30}\b(record|row|database|store)", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bdef\s+(save|persist|update|write)_\w+\b"),
            re.compile(r"\.(save|update|insert|commit)\s*\("),
            re.compile(r"\bUPDATE\b|\bINSERT\b|\bCOMMIT\b"),
        ),
    ),
    _Intent(
        key="publish_event",
        label="publish or emit a domain event",
        requirement_patterns=(
            re.compile(r"\bpublish\b", re.I),
            re.compile(r"\bemit\b", re.I),
            re.compile(r"\bevent\b", re.I),
            re.compile(r"\bnotify\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bpublish\s*\("),
            re.compile(r"\bemit\s*\("),
            re.compile(r"\bnotify\s*\("),
            re.compile(r"Event\("),
        ),
    ),
    _Intent(
        key="auth_guard",
        label="authenticate or authorise access",
        requirement_patterns=(
            re.compile(r"\bauthenticat", re.I),
            re.compile(r"\bauthori[sz]", re.I),
            re.compile(r"\bpermission\b", re.I),
            re.compile(r"\blog\s*?in\b", re.I),
        ),
        evidence_patterns=(
            re.compile(r"\bdef\s+(authenticate|authorize|authorise|login|require_auth)\b"),
            re.compile(r"\bauthenticate\s*\(|\bauthorize\s*\(|\bauthorise\s*\("),
            re.compile(r"raise\s+\w*(Auth|Permission|Unauthorized|Forbidden)\w*"),
        ),
        contradiction_patterns=_NEGATION_PATTERNS,
    ),
)


@dataclass
class _CodeCorpus:
    files: list[ScopeFileEvidence]
    symbols: list[ScopeSymbolEvidence]
    dependencies: list[ScopeDependencyEvidence]
    text: str
    paths_with_diff: list[str] = field(default_factory=list)
    paths_missing_diff: list[str] = field(default_factory=list)
    truncated_paths: list[str] = field(default_factory=list)


def classify_semantic_scope(
    spine: ScopeEvidenceSpine | None,
    *,
    availability: ScopeComparisonAvailability | None = None,
) -> SemanticScopeAnalysis:
    """Produce additive semantic assessments from an evidence spine."""
    limitations = list(_LIMITATIONS)
    if spine is not None:
        limitations.extend(spine.limitations)

    if availability in {
        ScopeComparisonAvailability.SKIPPED_NOT_REQUESTED,
        ScopeComparisonAvailability.SKIPPED_NO_PR,
        ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING,
        ScopeComparisonAvailability.SKIPPED_INCOMPLETE_TASK,
    } or availability is None and spine is None:
        reason = _availability_reason(availability)
        return SemanticScopeAnalysis(
            overall_classification=OverallSemanticScopeClassification.NOT_EVALUATED
            if availability
            in {
                ScopeComparisonAvailability.SKIPPED_NOT_REQUESTED,
                ScopeComparisonAvailability.SKIPPED_NO_PR,
            }
            else OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE,
            summary=SemanticScopeSummary(
                explanation=reason,
            ),
            requirements=[],
            evaluated_requirement_count=0,
            limitations=list(dict.fromkeys(limitations + [reason])),
            explanation=reason,
        )

    assert spine is not None
    requirements = _functional_requirements(spine)
    corpus = _corpus(spine)

    if not requirements:
        missing = ["No functional task requirements were available for semantic evaluation."]
        if spine.task and spine.task.completeness == "insufficient":
            missing.append("Task context is insufficient.")
        summary = SemanticScopeSummary(
            explanation="Semantic scope was not evaluated because no functional requirements were present."
        )
        return SemanticScopeAnalysis(
            overall_classification=OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE,
            summary=summary,
            requirements=[],
            evaluated_requirement_count=0,
            limitations=list(dict.fromkeys(limitations + missing)),
            explanation=summary.explanation,
        )

    if spine.task and spine.task.completeness == "insufficient" and not corpus.paths_with_diff:
        assessments = [
            _insufficient(
                req,
                missing=["Task context is insufficient and no usable diff evidence is available."],
                limitations=limitations,
            )
            for req in requirements
        ]
        return package_semantic_scope_assessments(assessments, limitations)

    assessments = [_assess_requirement(req, corpus, spine) for req in requirements]
    return package_semantic_scope_assessments(assessments, limitations)


def _availability_reason(availability: ScopeComparisonAvailability | None) -> str:
    if availability == ScopeComparisonAvailability.SKIPPED_NOT_REQUESTED:
        return "Semantic scope was not requested."
    if availability == ScopeComparisonAvailability.SKIPPED_NO_PR:
        return "Semantic scope requires a pull request identity."
    if availability == ScopeComparisonAvailability.SKIPPED_INCOMPLETE_TASK:
        return "Semantic scope was not evaluated because task context is incomplete."
    if availability == ScopeComparisonAvailability.SKIPPED_NO_USABLE_MAPPING:
        return (
            "Semantic scope was not evaluated because no usable PR→task mapping "
            "was available."
        )
    return "Semantic scope was not evaluated because evidence was unavailable."


def _functional_requirements(spine: ScopeEvidenceSpine) -> list[ScopeRequirementEvidence]:
    if spine.task is None:
        return []
    functional = [
        req
        for req in spine.task.requirements
        if req.kind in {RequirementKind.EXPLICIT, RequirementKind.DERIVED}
        and req.source_kind.value not in _CONTEXT_ONLY
    ]
    # Prefer explicit acceptance criteria, then inferred task requirements,
    # then other explicit functional fields (never silently zero requirements).
    criteria = [
        req
        for req in functional
        if req.source_kind == RequirementSourceKind.ACCEPTANCE_CRITERION
    ]
    if criteria:
        return criteria
    inferred = [
        req
        for req in functional
        if req.source_kind == RequirementSourceKind.INFERRED_FROM_TASK
    ]
    return inferred or functional


def _corpus(spine: ScopeEvidenceSpine) -> _CodeCorpus:
    texts: list[str] = []
    with_diff: list[str] = []
    missing: list[str] = []
    truncated: list[str] = []
    for item in spine.files:
        if item.diff_available and item.diff_excerpt:
            texts.append(item.diff_excerpt)
            with_diff.append(item.path)
            if item.diff_truncated:
                truncated.append(item.path)
        elif item.diff_available:
            with_diff.append(item.path)
        else:
            missing.append(item.path)
        texts.append(item.path)
    for symbol in spine.symbols:
        texts.append(f"{symbol.name} {symbol.kind} {symbol.file_path} {symbol.explanation}")
    for dep in spine.dependencies:
        texts.append(
            f"{dep.impacted_path} {dep.changed_path or ''} {dep.relationship_kind.value} "
            f"{dep.explanation}"
        )
    return _CodeCorpus(
        files=list(spine.files),
        symbols=list(spine.symbols),
        dependencies=list(spine.dependencies),
        text="\n".join(texts),
        paths_with_diff=with_diff,
        paths_missing_diff=missing,
        truncated_paths=truncated,
    )


def _assess_requirement(
    requirement: ScopeRequirementEvidence,
    corpus: _CodeCorpus,
    spine: ScopeEvidenceSpine,
) -> RequirementSemanticAssessment:
    """Conservative, domain-independent fallback (Stage 2).

    Does not consult ``_INTENTS``. Never awards ``implements`` /
    ``partially_implements``. Related signals without LLM interpretation yield
    ``insufficient_evidence`` rather than positive fulfilment or absence claims
    from pattern catalogues.
    """
    statement = requirement.statement
    lexical_hits = _lexical_tokens(statement) & _lexical_tokens(corpus.text)
    infra_only = bool(corpus.files) and all(_is_infra(item.path) for item in corpus.files)

    citations: list[SemanticEvidenceCitation] = []
    related_paths: set[str] = set()
    related_symbols: set[str] = set()
    dep_ids: list[str] = []
    missing: list[str] = []
    limitations = [
        "Lexical overlap is treated as weak context, not implementation proof.",
        "Deterministic fallback does not use business-domain intent catalogues; "
        "positive fulfilment requires evidence-grounded LLM assessment.",
    ]

    # Generic contradiction / disablement signals only (domain-independent).
    negation_hit = _find_pattern(
        _NEGATION_PATTERNS,
        corpus,
        executable_only=False,
        include_tests=False,
        include_corpus_fallback=False,
    )
    has_contradiction = negation_hit is not None
    if negation_hit is not None:
        path, excerpt = negation_hit
        related_paths.add(path)
        citations.append(
            SemanticEvidenceCitation(
                kind="contradiction",
                reference=path,
                origin=ScopeEvidenceOrigin.DIRECT,
                excerpt=excerpt,
                path=path,
                requirement_id=requirement.requirement_id,
                detail="explicit_negation",
            )
        )

    # Symbol evidence: names that share requirement vocabulary (never fulfilment).
    for symbol in corpus.symbols:
        if _symbol_related(symbol, lexical_hits):
            related_symbols.add(symbol.stable_key)
            related_paths.add(symbol.file_path)
            citations.append(
                SemanticEvidenceCitation(
                    kind="symbol_change",
                    reference=symbol.stable_key,
                    origin=ScopeEvidenceOrigin.DIRECT,
                    excerpt=f"{symbol.change_kind.value} {symbol.kind} {symbol.name}",
                    path=symbol.file_path,
                    symbol_stable_key=symbol.stable_key,
                    requirement_id=requirement.requirement_id,
                )
            )

    # Dependency edges are supporting context only.
    dep_support = False
    for dep in corpus.dependencies:
        if _dependency_related(dep, related_paths, lexical_hits):
            dep_support = True
            dep_ids.append(dep.finding_id)
            origin = (
                ScopeEvidenceOrigin.DIRECT
                if dep.impact_effect == ImpactEffectKind.DIRECT
                else ScopeEvidenceOrigin.INDIRECT
            )
            citations.append(
                SemanticEvidenceCitation(
                    kind="dependency_relation",
                    reference=dep.finding_id,
                    origin=origin,
                    excerpt=dep.explanation[:300],
                    path=dep.impacted_path,
                    requirement_id=requirement.requirement_id,
                    detail=(
                        f"effect={dep.impact_effect.value if dep.impact_effect else 'unknown'};"
                        f"depth={dep.depth}"
                    ),
                )
            )
            if dep.changed_path:
                related_paths.add(dep.changed_path)
            related_paths.add(dep.impacted_path)

    if corpus.paths_missing_diff:
        missing.extend(f"Missing diff for '{path}'." for path in corpus.paths_missing_diff)
    if corpus.truncated_paths:
        missing.extend(f"Truncated diff for '{path}'." for path in corpus.truncated_paths)
    if spine.missing_evidence and not has_contradiction:
        missing.extend(spine.missing_evidence[:5])

    has_lexical = len(lexical_hits) >= 2
    weak_lexical = len(lexical_hits) == 1
    has_diff = bool(corpus.paths_with_diff)
    related_signal = has_lexical or weak_lexical or bool(related_symbols) or dep_support

    if has_contradiction and has_diff:
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.CONTRADICTS,
            certainty=EvidenceCertainty.HIGH
            if any("always" in (c.excerpt or "").lower() for c in citations)
            else EvidenceCertainty.MEDIUM,
            explanation=(
                "Diff evidence shows explicit disablement or rejection of required "
                "behaviour."
            ),
            related_paths=sorted(related_paths),
            related_symbols=sorted(related_symbols),
            supported_intents=[],
            unsupported_intents=[statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations,
        )

    if not has_diff and related_signal:
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
            certainty=EvidenceCertainty.LOW if has_lexical else EvidenceCertainty.NONE,
            explanation=(
                "Path or symbol cues relate to the requirement, but missing or unavailable "
                "diffs prevent a behavioural conclusion."
            ),
            related_paths=sorted({item.path for item in corpus.files}),
            related_symbols=sorted(related_symbols),
            supported_intents=[],
            unsupported_intents=[statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing or ["No usable diff excerpts were available."],
            limitations=limitations,
        )

    if not has_diff and not related_signal:
        return _insufficient(
            requirement,
            missing=missing or ["No usable code evidence was available for this requirement."],
            limitations=limitations,
        )

    if infra_only and related_signal:
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.RELATED_SUPPORTING,
            certainty=EvidenceCertainty.LOW,
            explanation=(
                "Changes appear to be infrastructure or supporting configuration with "
                "only weak relation to the requirement; they do not demonstrate fulfilment."
            ),
            related_paths=sorted(item.path for item in corpus.files),
            related_symbols=sorted(related_symbols),
            supported_intents=[],
            unsupported_intents=[statement],
            supporting_functionality=[
                "Changed infrastructure is related context, not implementation of the requested behavior."
            ],
            missing_functionality=[
                "No changed production behavior demonstrates this requirement."
            ],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations,
        )

    # File-path + diff tokens only (symbol metadata in corpus can inflate hits).
    file_blob = "\n".join(
        f"{item.path}\n{item.diff_excerpt or ''}" for item in corpus.files
    )
    file_lexical_hits = _lexical_tokens(statement) & _lexical_tokens(file_blob)
    file_has_lexical = len(file_lexical_hits) >= 2
    file_weak_lexical = len(file_lexical_hits) == 1

    if (
        related_symbols
        and not file_has_lexical
        and not file_weak_lexical
        and not dep_support
        and not has_lexical
        and not weak_lexical
    ):
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.AMBIGUOUS,
            certainty=EvidenceCertainty.LOW,
            explanation=(
                "Changed symbol names relate to the requirement vocabulary, but a shared "
                "symbol name is not proof of equivalent behaviour without supporting diffs."
            ),
            related_paths=sorted(related_paths),
            related_symbols=sorted(related_symbols),
            supported_intents=[],
            unsupported_intents=[statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations,
        )

    # Related signals without domain-intent proof: conservative insufficient.
    # Do not convert lexical/dependency/symbol relation into implements,
    # partially_implements, or not_implemented — those require LLM interpretation
    # of the Phase-2 package (or incomplete-retrieval handling there).
    if has_diff and related_signal:
        related_paths.update(_paths_for_tokens(corpus, lexical_hits))
        package_incomplete = _requirement_package_incomplete(
            requirement.requirement_id, spine
        )
        extra_missing = list(missing)
        if package_incomplete:
            extra_missing.append(
                "Requirement evidence retrieval is incomplete, so absent behavior "
                "cannot be concluded."
            )
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
            certainty=EvidenceCertainty.LOW if has_lexical else EvidenceCertainty.NONE,
            explanation=(
                "Changed code shares vocabulary or structural relation with the "
                "requirement, but deterministic fallback cannot interpret arbitrary "
                "acceptance criteria or award fulfilment. Await evidence-grounded "
                "LLM assessment of the Phase-2 requirement evidence package."
            ),
            related_paths=sorted(related_paths),
            related_symbols=sorted(related_symbols),
            supported_intents=[],
            unsupported_intents=[statement],
            dependency_finding_ids=dep_ids,
            evidence=citations
            + (
                [
                    SemanticEvidenceCitation(
                        kind="lexical_overlap",
                        reference=requirement.requirement_id,
                        origin=ScopeEvidenceOrigin.DERIVED,
                        excerpt=", ".join(sorted(lexical_hits)[:12]),
                        requirement_id=requirement.requirement_id,
                        detail="token_overlap_only",
                    )
                ]
                if lexical_hits
                else []
            ),
            supporting_functionality=(
                [
                    "Dependency and call-chain findings show relationships only; "
                    "they do not prove fulfilment."
                ]
                if dep_support
                else []
            ),
            missing_evidence=extra_missing,
            limitations=limitations
            + [
                "Related lexical, symbol, or dependency signals are not treated as "
                "implementation proof or as proof of absence."
            ],
        )

    # Diff present, no relation → unrelated (maps user-facing out_of_scope).
    if has_diff and not related_signal:
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.UNRELATED,
            certainty=EvidenceCertainty.MEDIUM,
            explanation=(
                "Available diffs and symbols do not evidence a relationship to this "
                "requirement."
            ),
            related_paths=[],
            related_symbols=[],
            supported_intents=[],
            unsupported_intents=[statement],
            dependency_finding_ids=[],
            evidence=[],
            missing_evidence=missing,
            limitations=limitations,
        )

    return RequirementSemanticAssessment(
        requirement_id=requirement.requirement_id,
        statement=statement,
        source_kind=requirement.source_kind.value,
        classification=SemanticFulfilmentClassification.AMBIGUOUS,
        certainty=EvidenceCertainty.LOW,
        explanation=(
            "Available evidence supports more than one interpretation and cannot be "
            "classified reliably as fulfilment or non-relation."
        ),
        related_paths=sorted(related_paths),
        related_symbols=sorted(related_symbols),
        supported_intents=[],
        unsupported_intents=[statement],
        dependency_finding_ids=dep_ids,
        evidence=citations,
        missing_evidence=missing,
        limitations=limitations,
    )


def _insufficient(
    requirement: ScopeRequirementEvidence,
    *,
    missing: list[str],
    limitations: list[str],
) -> RequirementSemanticAssessment:
    return RequirementSemanticAssessment(
        requirement_id=requirement.requirement_id,
        statement=requirement.statement,
        source_kind=requirement.source_kind.value,
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.NONE,
        explanation="Required source evidence is unavailable or too weak to support a conclusion.",
        related_paths=[],
        related_symbols=[],
        supported_intents=[],
        unsupported_intents=[requirement.statement],
        dependency_finding_ids=[],
        evidence=[],
        missing_evidence=missing,
        limitations=limitations,
    )


def _requirement_package_incomplete(
    requirement_id: str, spine: ScopeEvidenceSpine
) -> bool:
    """True when Phase-2 evidence for this requirement leaves absence unproven.

    C5.1: incomplete repository retrieval **or** incomplete baseline
    availability both count. Spines without any packages (legacy fixtures)
    fall back to diff-inventory completeness alone. When packages are present,
    a missing or incomplete package must not be treated as proof of absence.
    """
    packages = spine.requirement_evidence_packages or []
    if not packages:
        return False
    package = next(
        (item for item in packages if item.requirement_id == requirement_id),
        None,
    )
    if package is None:
        return True
    if not package.retrieval_complete or not package.baseline_complete:
        return True
    # Only requirement-owned decisive omissions mark retrieval incomplete.
    # Supporting-only / shared extras must not fail-close the package.
    for note in package.omitted_evidence or []:
        text = note.lower()
        if "owned=yes" in text:
            return True
        if "omission=kind_budget" in text or "omission=package_char_budget" in text:
            # Kind/char budget notes from own packaging — decisive when they
            # name fulfilment-capable kinds.
            if any(
                token in text
                for token in (
                    "type=diff",
                    "type=head_source",
                    "type=baseline_source",
                    "type=changed_symbol",
                )
            ):
                return True
    return False


def _nonfulfilment_assessment(
    requirement: ScopeRequirementEvidence,
    corpus: _CodeCorpus,
    *,
    spine: ScopeEvidenceSpine,
    intents: list[_Intent] | None = None,
    related_paths: set[str],
    related_symbols: set[str],
    dependency_ids: list[str],
    citations: list[SemanticEvidenceCitation],
    missing: list[str],
) -> RequirementSemanticAssessment:
    """Conservative related-but-unproven helper (Stage 2).

    Never awards ``not_implemented`` from missing intent-pattern matches.
    Incomplete retrieval and related lexical/dependency cues remain
    ``insufficient_evidence``. ``not_implemented`` is reserved for evidence-
    grounded LLM assessment against a complete Phase-2 package.
    """
    _ = intents
    _ = corpus
    package_incomplete = _requirement_package_incomplete(
        requirement.requirement_id, spine
    )
    supporting: list[str] = []
    if related_symbols:
        supporting.append(
            "Changed symbol names are related context but do not demonstrate the requested behavior."
        )
    if dependency_ids:
        supporting.append(
            "Dependency and call-chain findings show relationships only; they do not prove fulfilment."
        )
    if not supporting and related_paths:
        supporting.append(
            "Changed files share requirement vocabulary, but lexical overlap is not implementation evidence."
        )

    missing_evidence = list(missing)
    if package_incomplete:
        missing_evidence.append(
            "Requirement evidence retrieval is incomplete, so absent behavior "
            "cannot be concluded."
        )
    else:
        missing_evidence.append(
            "Deterministic fallback cannot establish absence of behaviour without "
            "LLM interpretation of the requirement evidence package."
        )

    return RequirementSemanticAssessment(
        requirement_id=requirement.requirement_id,
        statement=requirement.statement,
        source_kind=requirement.source_kind.value,
        classification=SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE,
        certainty=EvidenceCertainty.NONE,
        explanation=(
            "Related changed code was found, but deterministic fallback cannot "
            "interpret the acceptance criterion or prove absence of the expected "
            "behaviour. Await evidence-grounded LLM assessment."
        ),
        related_paths=sorted(related_paths),
        related_symbols=sorted(related_symbols),
        supported_intents=[],
        unsupported_intents=[requirement.statement],
        dependency_finding_ids=dependency_ids,
        evidence=list(citations),
        supporting_functionality=supporting,
        missing_functionality=[],
        missing_evidence=missing_evidence,
        limitations=[
            "Changed symbols and dependency relationships are supporting context "
            "only; they cannot prove requirement fulfilment or absence.",
        ],
    )


def _annotate_requirement_origin(
    assessment: RequirementSemanticAssessment,
) -> RequirementSemanticAssessment:
    if assessment.requirement_origin is not None:
        return assessment
    source = (assessment.source_kind or "").strip().lower()
    if source in {
        RequirementSourceKind.ACCEPTANCE_CRITERION.value,
        "",
    }:
        origin = "explicit_acceptance_criterion"
    elif source == RequirementSourceKind.INFERRED_FROM_TASK.value:
        origin = "inferred_from_task"
    else:
        return assessment
    return assessment.model_copy(update={"requirement_origin": origin})


def package_semantic_scope_assessments(
    assessments: list[RequirementSemanticAssessment],
    limitations: list[str],
) -> SemanticScopeAnalysis:
    """Pure roll-up: overall/summary from finalized requirement classifications.

    Does not rewrite per-requirement classifications (only annotates
    ``requirement_origin`` when missing).
    """
    assessments = [_annotate_requirement_origin(item) for item in assessments]
    buckets: dict[SemanticFulfilmentClassification, list[str]] = {
        item: [] for item in SemanticFulfilmentClassification
    }
    for assessment in assessments:
        buckets[assessment.classification].append(assessment.requirement_id)

    # Overall PR-contribution roll-up prefers acceptance criteria when present so
    # title/description rows do not force "partially addressed".
    overall_buckets = _overall_buckets_for_roll_up(assessments)
    overall = _overall(overall_buckets)
    summary = SemanticScopeSummary(
        implemented_requirement_ids=buckets[SemanticFulfilmentClassification.IMPLEMENTS],
        modified_requirement_ids=buckets[SemanticFulfilmentClassification.MODIFIED],
        partially_implemented_requirement_ids=buckets[
            SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
        ],
        not_implemented_requirement_ids=buckets[
            SemanticFulfilmentClassification.NOT_IMPLEMENTED
        ],
        related_supporting_requirement_ids=buckets[
            SemanticFulfilmentClassification.RELATED_SUPPORTING
        ],
        unrelated_requirement_ids=buckets[SemanticFulfilmentClassification.UNRELATED],
        contradicted_requirement_ids=buckets[SemanticFulfilmentClassification.CONTRADICTS],
        insufficient_evidence_requirement_ids=buckets[
            SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE
        ],
        ambiguous_requirement_ids=buckets[SemanticFulfilmentClassification.AMBIGUOUS],
        explanation=_summary_explanation(
            overall, overall_buckets, _roll_up_requirement_count(assessments)
        ),
    )
    return SemanticScopeAnalysis(
        overall_classification=overall,
        summary=summary,
        requirements=assessments,
        evaluated_requirement_count=len(assessments),
        limitations=list(dict.fromkeys(limitations)),
        explanation=summary.explanation,
    )


def _is_authoritative_requirement_assessment(
    assessment: RequirementSemanticAssessment,
) -> bool:
    """Acceptance criteria and task-inferred requirements drive overall roll-up."""
    source = (assessment.source_kind or "").strip().lower()
    return source in {
        RequirementSourceKind.ACCEPTANCE_CRITERION.value,
        RequirementSourceKind.INFERRED_FROM_TASK.value,
        "",
    }


def _overall_buckets_for_roll_up(
    assessments: list[RequirementSemanticAssessment],
) -> dict[SemanticFulfilmentClassification, list[str]]:
    criteria = [
        item for item in assessments if _is_authoritative_requirement_assessment(item)
    ]
    selected = criteria or list(assessments)
    buckets: dict[SemanticFulfilmentClassification, list[str]] = {
        item: [] for item in SemanticFulfilmentClassification
    }
    for assessment in selected:
        buckets[assessment.classification].append(assessment.requirement_id)
    return buckets


def _roll_up_requirement_count(
    assessments: list[RequirementSemanticAssessment],
) -> int:
    criteria = [
        item for item in assessments if _is_authoritative_requirement_assessment(item)
    ]
    return len(criteria) if criteria else len(assessments)


def _overall(
    buckets: dict[SemanticFulfilmentClassification, list[str]],
) -> OverallSemanticScopeClassification:
    """Roll up requirement outcomes into the overall task decision.

    Satisfied outcomes are ``implements``, ``modified``, and ``related_supporting``
    (already implemented). When every authoritative requirement is satisfied, the
    overall result is IN SCOPE (``fully_addressed``) — including the case where
    all requirements were already implemented before the PR.
    """
    if buckets[SemanticFulfilmentClassification.CONTRADICTS]:
        return OverallSemanticScopeClassification.CONTRADICTED

    has_implements = bool(buckets[SemanticFulfilmentClassification.IMPLEMENTS])
    has_modified = bool(buckets[SemanticFulfilmentClassification.MODIFIED])
    has_already = bool(buckets[SemanticFulfilmentClassification.RELATED_SUPPORTING])
    has_partial = bool(buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS])
    has_not_completed = bool(buckets[SemanticFulfilmentClassification.NOT_IMPLEMENTED])
    has_out = bool(buckets[SemanticFulfilmentClassification.UNRELATED])
    has_unproven = bool(
        buckets[SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE]
        or buckets[SemanticFulfilmentClassification.AMBIGUOUS]
    )
    has_pr_delivery = has_implements or has_modified
    has_satisfied = has_pr_delivery or has_already

    # All requested functionality satisfied (new, modified, or already present).
    if (
        has_satisfied
        and not has_partial
        and not has_not_completed
        and not has_out
        and not has_unproven
    ):
        return OverallSemanticScopeClassification.FULLY_ADDRESSED

    # Some delivery or partial work alongside gaps / unresolved items.
    # Already-implemented plus incomplete/not-completed peers is also partial.
    if has_pr_delivery or has_partial or (has_already and has_not_completed):
        return OverallSemanticScopeClassification.PARTIALLY_ADDRESSED

    # Already-implemented plus unresolved evidence elsewhere.
    if has_already and has_unproven:
        return OverallSemanticScopeClassification.PARTIALLY_ADDRESSED

    if has_out and not has_satisfied and not has_unproven:
        return OverallSemanticScopeClassification.UNSUPPORTED

    if has_unproven:
        return OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE

    if has_not_completed and not has_satisfied:
        return OverallSemanticScopeClassification.UNSUPPORTED

    return OverallSemanticScopeClassification.AMBIGUOUS


def _summary_explanation(
    overall: OverallSemanticScopeClassification,
    buckets: dict[SemanticFulfilmentClassification, list[str]],
    total: int,
) -> str:
    parts = [f"Evaluated {total} authoritative requirement(s)."]
    implemented = len(buckets[SemanticFulfilmentClassification.IMPLEMENTS])
    modified = len(buckets[SemanticFulfilmentClassification.MODIFIED])
    partial = len(buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS])
    supporting = len(buckets[SemanticFulfilmentClassification.RELATED_SUPPORTING])
    not_completed = len(buckets[SemanticFulfilmentClassification.NOT_IMPLEMENTED])
    out_of_scope = len(buckets[SemanticFulfilmentClassification.UNRELATED])
    unproven = len(
        buckets[SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE]
    ) + len(buckets[SemanticFulfilmentClassification.AMBIGUOUS])
    if buckets[SemanticFulfilmentClassification.CONTRADICTS]:
        parts.append(
            "At least one requirement is contradicted by diff evidence and is not "
            "hidden by positive results elsewhere."
        )
    parts.append(
        f"Implemented: {implemented}; modified: {modified}; already implemented: "
        f"{supporting}; partially completed: {partial}; not completed: "
        f"{not_completed}; out of scope: {out_of_scope}; insufficient evidence: "
        f"{unproven}."
    )
    parts.append(f"Overall semantic scope: {overall.value}.")
    parts.append(
        "Already-implemented requirements count toward overall IN SCOPE when all "
        "requested functionality is satisfied."
    )
    return " ".join(parts)


def _requested_intents(statement: str) -> list[_Intent]:
    found = [
        intent
        for intent in _INTENTS
        if any(p.search(statement) for p in intent.requirement_patterns)
    ]
    keys = {intent.key for intent in found}
    # Inventory quantity enforcement is not generic input validation.
    if "inventory_qty_enforcement" in keys:
        found = [intent for intent in found if intent.key != "validate_input"]
    # Totals recalculation / qty enforcement must not inherit reporting intents
    # from shared "availability" vocabulary in the same sentence.
    _reporting = {
        "report_availability_status",
        "identify_inactive_unavailable",
        "detect_stock_unavailability",
        "communicate_unavailable_cart",
        "cart_availability_consistency",
    }
    if "recalculate_cart_totals" in keys:
        found = [intent for intent in found if intent.key not in _reporting]
    if "inventory_qty_enforcement" in keys:
        found = [
            intent
            for intent in found
            if intent.key not in _reporting and intent.key != "reject_insufficient"
        ]
    # Availability reporting/status intents are not stock-reservation rejection.
    keys = {intent.key for intent in found}
    if keys & _reporting and "reject_insufficient" in keys:
        # Keep reject_insufficient only when the statement clearly requires failure.
        if not re.search(r"\b(reject|fail|error|raise|abort)\b", statement, re.I):
            found = [intent for intent in found if intent.key != "reject_insufficient"]
    return found


# Source kinds that must not independently drive file In-Scope classification.
_FILE_SCOPE_NON_AUTHORITATIVE_SOURCES = frozenset(
    {
        RequirementSourceKind.TITLE.value,
        RequirementSourceKind.DESCRIPTION.value,
    }
)


def derive_semantic_file_scope_groups(
    assessments: list[RequirementSemanticAssessment],
) -> dict[str, list[str]]:
    """Derive file buckets from validated acceptance-criterion assessments.

    Groups use grounded evidence paths (citation provenance), not filename or
    keyword overlap alone. Title/description and non-AC sources cannot
    independently classify files.

    - ``implements`` / ``modified`` → in_scope (PR-relevant fulfilment or change)
    - ``partially_implements`` → partially_in_scope (partial PR delivery)
    - ``related_supporting`` / insufficient / ambiguous → leave unclassified
      (already-implemented or unproven is not "partially implemented by this PR")
    - ``not_implemented`` / ``unrelated`` / ``contradicts`` → out_of_scope

    Mixed authoritative signals resolve consistently with the UI fallback:
    in_scope+out_of_scope or in_scope+partially_in_scope → partially_in_scope.
    Files with no authoritative PR-delivery or out-of-scope signal are omitted.
    """
    in_scope_signal = {
        SemanticFulfilmentClassification.IMPLEMENTS,
        SemanticFulfilmentClassification.MODIFIED,
    }
    partial_signal = {
        SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
    }
    out_scope_signal = {
        SemanticFulfilmentClassification.NOT_IMPLEMENTED,
        SemanticFulfilmentClassification.UNRELATED,
        SemanticFulfilmentClassification.CONTRADICTS,
    }

    by_path: dict[str, set[str]] = {}
    for assessment in assessments:
        if not _authoritative_file_scope_assessment(assessment):
            continue
        if assessment.classification in in_scope_signal:
            bucket = "in_scope"
        elif assessment.classification in partial_signal:
            bucket = "partially_in_scope"
        elif assessment.classification in out_scope_signal:
            bucket = "out_of_scope"
        else:
            # related_supporting / insufficient / ambiguous: not PR partial delivery.
            continue
        for path in _grounded_file_scope_paths(assessment, bucket=bucket):
            by_path.setdefault(path, set()).add(bucket)

    groups: dict[str, list[str]] = {
        "in_scope": [],
        "partially_in_scope": [],
        "out_of_scope": [],
    }
    for path, buckets in sorted(by_path.items()):
        if "in_scope" in buckets and (
            "out_of_scope" in buckets or "partially_in_scope" in buckets
        ):
            resolved = "partially_in_scope"
        elif "in_scope" in buckets:
            resolved = "in_scope"
        elif "partially_in_scope" in buckets:
            resolved = "partially_in_scope"
        else:
            resolved = "out_of_scope"
        groups[resolved].append(path)
    return groups


def _authoritative_file_scope_assessment(
    assessment: RequirementSemanticAssessment,
) -> bool:
    source = (assessment.source_kind or "").strip().lower()
    if source in _FILE_SCOPE_NON_AUTHORITATIVE_SOURCES:
        return False
    if source in {
        RequirementSourceKind.ACCEPTANCE_CRITERION.value,
        RequirementSourceKind.INFERRED_FROM_TASK.value,
        "",
    }:
        return True
    if source in {
        RequirementSourceKind.ASSIGNMENT.value,
        RequirementSourceKind.PROJECT.value,
        RequirementSourceKind.REPOSITORY_ASSOCIATION.value,
        RequirementSourceKind.DEPENDENCY.value,
    }:
        return False
    return True


_NON_GROUNDING_CITATION_KINDS = frozenset(
    {
        "lexical_overlap",
        "dependency_relation",
    }
)


def _grounded_file_scope_paths(
    assessment: RequirementSemanticAssessment,
    *,
    bucket: str,
) -> list[str]:
    """Paths demonstrated by validated evidence for this AC assessment.

    Prefer citation paths with behavioural/diff/test provenance. Lexical overlap
    and dependency edges alone never place a file ``in_scope``. When the
    assessment has no citation list (legacy fixtures), ``related_paths`` are used.
    """
    grounded: list[str] = []
    for citation in assessment.evidence:
        kind = (citation.kind or "").strip().lower()
        if kind in _NON_GROUNDING_CITATION_KINDS:
            continue
        path = (citation.path or "").strip()
        if path:
            grounded.append(path)
    grounded = list(dict.fromkeys(grounded))
    related = [path.strip() for path in assessment.related_paths if path.strip()]
    if grounded:
        return grounded
    if bucket == "in_scope" and assessment.evidence:
        # Citations exist but are only lexical/dependency — not fulfilment paths.
        return []
    return related


def _lexical_tokens(text: str) -> set[str]:
    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    raw = re.findall(r"[a-zA-Z][a-zA-Z0-9]{2,}", expanded.lower())
    return {token for token in raw if token not in _STOPWORDS}


def _is_infra(path: str) -> bool:
    lowered = path.lower()
    return any(marker in lowered for marker in _INFRA_MARKERS)


def _is_test_path(path: str) -> bool:
    lowered = path.lower().replace("\\", "/")
    name = lowered.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{lowered}"
        or lowered.startswith("tests/")
        or name.startswith("test_")
        or name.endswith("_test.py")
    )


def _strip_docstrings(text: str) -> str:
    """Remove triple-quoted docstrings so prose cannot fake behavioural evidence."""
    return re.sub(r'(?s)(""".*?"""|\'\'\'.*?\'\'\')', "", text)


def _executable_diff_text(text: str) -> str:
    """Drop comments, docstrings, and clearly disabled/unreachable branches."""
    text = _strip_docstrings(text)
    lines = text.splitlines()
    kept: list[str] = []
    skip_indent: int | None = None
    for line in lines:
        raw = line
        # Diff prefixes are evidence wrappers; inspect the code portion.
        if raw.startswith(("+", "-", " ")):
            code_line = raw[1:]
            prefix = raw[:1]
        else:
            code_line = raw
            prefix = ""
        stripped = code_line.lstrip()
        indent = len(code_line) - len(stripped)
        if skip_indent is not None:
            if not stripped:
                continue
            if indent > skip_indent:
                continue
            skip_indent = None
        if stripped.startswith("#"):
            continue
        if re.match(r"if\s+(False|0|TYPE_CHECKING)\s*:", stripped):
            skip_indent = indent
            continue
        without_comment = re.split(r"\s+#", code_line, maxsplit=1)[0].rstrip()
        if not without_comment.strip():
            continue
        kept.append(f"{prefix}{without_comment}" if prefix else without_comment)
    return "\n".join(kept)


def _find_intent_evidence(
    intent: _Intent,
    corpus: _CodeCorpus,
) -> tuple[str, str] | None:
    """Locate behavioural evidence for an intent, honouring test-path rules."""
    if intent.tests_only:
        return _find_pattern(
            intent.evidence_patterns,
            corpus,
            executable_only=True,
            include_tests=True,
            tests_only=True,
            include_corpus_fallback=False,
        )
    hit = _find_pattern(
        intent.evidence_patterns,
        corpus,
        executable_only=True,
        include_tests=False,
        include_corpus_fallback=False,
    )
    if hit is not None:
        return hit
    if intent.evidence_from_tests:
        return _find_pattern(
            intent.evidence_patterns,
            corpus,
            executable_only=True,
            include_tests=True,
            tests_only=True,
            include_corpus_fallback=False,
        )
    return None


def _find_pattern(
    patterns: tuple[re.Pattern[str], ...],
    corpus: _CodeCorpus,
    *,
    executable_only: bool = False,
    include_tests: bool = True,
    tests_only: bool = False,
    include_corpus_fallback: bool = True,
) -> tuple[str, str] | None:
    if not patterns:
        return None
    for item in corpus.files:
        blob = item.diff_excerpt or ""
        if not blob:
            continue
        is_test = _is_test_path(item.path)
        if tests_only and not is_test:
            continue
        if not include_tests and is_test:
            continue
        search_blob = _executable_diff_text(blob) if executable_only else blob
        if not search_blob.strip():
            continue
        for pattern in patterns:
            match = pattern.search(search_blob)
            if match:
                start = max(0, match.start() - 40)
                end = min(len(search_blob), match.end() + 80)
                return item.path, search_blob[start:end].strip()
    if not include_corpus_fallback:
        return None
    # Fallback is never treated as production behavioural proof.
    if executable_only:
        return None
    for pattern in patterns:
        match = pattern.search(corpus.text)
        if match:
            start = max(0, match.start() - 40)
            end = min(len(corpus.text), match.end() + 80)
            return "evidence_corpus", corpus.text[start:end].strip()
    return None


def _symbol_related(
    symbol: ScopeSymbolEvidence,
    lexical_hits: set[str],
) -> bool:
    """True when a changed symbol name shares requirement vocabulary."""
    if symbol.change_kind == SymbolRevisionChangeKind.DELETED and not lexical_hits:
        return False
    name = symbol.name.lower()
    name_tokens = _lexical_tokens(symbol.name)
    if lexical_hits & name_tokens:
        return True
    return bool(lexical_hits and name in lexical_hits)


def _dependency_related(
    dep: ScopeDependencyEvidence,
    related_paths: set[str],
    lexical_hits: set[str],
) -> bool:
    """True when a dependency edge shares paths or requirement vocabulary."""
    paths = {dep.impacted_path, dep.changed_path or ""}
    if related_paths & paths:
        return True
    blob = f"{dep.impacted_path} {dep.changed_path or ''} {dep.explanation}".lower()
    return bool(lexical_hits and any(token in blob for token in lexical_hits))


def _symbol_supports(
    symbol: ScopeSymbolEvidence,
    intents: list[_Intent],
    lexical_hits: set[str],
) -> bool:
    """Legacy intent-keyed helper retained unused on the Stage 2 primary path."""
    _ = intents
    return _symbol_related(symbol, lexical_hits)


def _dependency_relevant(
    dep: ScopeDependencyEvidence,
    related_paths: set[str],
    lexical_hits: set[str],
    intents: list[_Intent],
) -> bool:
    """Legacy intent-keyed helper retained unused on the Stage 2 primary path."""
    _ = intents
    return _dependency_related(dep, related_paths, lexical_hits)


def _paths_for_tokens(corpus: _CodeCorpus, tokens: set[str]) -> list[str]:
    paths: list[str] = []
    for item in corpus.files:
        blob = f"{item.path}\n{item.diff_excerpt or ''}".lower()
        if any(token in blob for token in tokens):
            paths.append(item.path)
    return paths


def _certainty_for_behaviour(
    *,
    supported_count: int,
    truncated: bool,
    dep_support: bool,
) -> EvidenceCertainty:
    """High certainty requires multiple behavioural proofs in executable code.

    Dependency links may reinforce medium certainty but never create high
    certainty from a single weak behavioural hit alone.
    """
    if truncated:
        return EvidenceCertainty.MEDIUM if supported_count else EvidenceCertainty.LOW
    if supported_count >= 2:
        return EvidenceCertainty.HIGH
    if supported_count == 1:
        return EvidenceCertainty.MEDIUM
    if dep_support:
        return EvidenceCertainty.LOW
    return EvidenceCertainty.LOW
