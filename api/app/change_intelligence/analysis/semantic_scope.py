"""Phase 8.2 — deterministic semantic scope classifier.

Uses the Phase 8.1 evidence spine. Lexical overlap and filenames never alone
produce ``implements`` or high certainty. Does not alter Module 5/6
classifications or downstream decisions.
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


# Explicit rejection of required behaviour — checked in comments and code.
_NEGATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"do not reserve", re.I),
    re.compile(r"reservation disabled", re.I),
    re.compile(r"skip(?:ping)?\s+reservation", re.I),
    re.compile(r"raise\s+NotImplementedError", re.I),
    re.compile(r"always\s+(allow|accept|succeed)", re.I),
    re.compile(r"ignore\s+(stock|inventory|insufficient|validation)", re.I),
    re.compile(r"never\s+reject", re.I),
    re.compile(r"#\s*always allow", re.I),
    re.compile(r"validation disabled", re.I),
    re.compile(r"do not (validate|normali[sz]e|retry|authenticate)", re.I),
)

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
    # Broader intents derived from common acceptance-criteria language (Phase 8.3).
    _Intent(
        key="validate_input",
        label="validate or normalise input",
        requirement_patterns=(
            re.compile(r"\bvalidat", re.I),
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
        return _package(assessments, limitations)

    assessments = [_assess_requirement(req, corpus, spine) for req in requirements]
    return _package(assessments, limitations)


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
    return [
        req
        for req in spine.task.requirements
        if req.kind == RequirementKind.EXPLICIT
        and req.source_kind.value not in _CONTEXT_ONLY
    ]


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
    statement = requirement.statement
    intents = _requested_intents(statement)
    lexical_hits = _lexical_tokens(statement) & _lexical_tokens(corpus.text)
    infra_only = bool(corpus.files) and all(_is_infra(item.path) for item in corpus.files)

    supported: list[str] = []
    unsupported: list[str] = []
    contradicted: list[str] = []
    citations: list[SemanticEvidenceCitation] = []
    related_paths: set[str] = set()
    related_symbols: set[str] = set()
    dep_ids: list[str] = []
    missing: list[str] = []
    limitations = [
        "Lexical overlap is treated as weak context, not implementation proof.",
    ]

    # Negation may appear in comments or production code; never ignore it.
    negation_hit = _find_pattern(
        _NEGATION_PATTERNS,
        corpus,
        executable_only=False,
        include_tests=False,
        include_corpus_fallback=False,
    )

    for intent in intents:
        contradicted_hit = _find_pattern(
            intent.contradiction_patterns,
            corpus,
            executable_only=False,
            include_tests=False,
            include_corpus_fallback=False,
        )
        if contradicted_hit is None and negation_hit is not None:
            contradicted_hit = negation_hit
        if contradicted_hit is not None:
            contradicted.append(intent.label)
            path, excerpt = contradicted_hit
            related_paths.add(path)
            citations.append(
                SemanticEvidenceCitation(
                    kind="contradiction",
                    reference=path,
                    origin=ScopeEvidenceOrigin.DIRECT,
                    excerpt=excerpt,
                    path=path,
                    requirement_id=requirement.requirement_id,
                    detail=intent.key,
                )
            )
            continue
        # Positive fulfilment evidence must be executable production code, not
        # comments, disabled branches, or test fixtures.
        evidence_hit = _find_pattern(
            intent.evidence_patterns,
            corpus,
            executable_only=True,
            include_tests=False,
            include_corpus_fallback=False,
        )
        if evidence_hit is not None:
            supported.append(intent.label)
            path, excerpt = evidence_hit
            related_paths.add(path)
            citations.append(
                SemanticEvidenceCitation(
                    kind="behavioural_evidence",
                    reference=path,
                    origin=ScopeEvidenceOrigin.DIRECT,
                    excerpt=excerpt,
                    path=path,
                    requirement_id=requirement.requirement_id,
                    detail=intent.key,
                )
            )
        else:
            unsupported.append(intent.label)

    # Symbol evidence: changed symbols whose names align with requested intents.
    for symbol in corpus.symbols:
        if _symbol_supports(symbol, intents, lexical_hits):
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

    # Dependency context strengthens supporting/implements but never alone.
    dep_support = False
    for dep in corpus.dependencies:
        if _dependency_relevant(dep, related_paths, lexical_hits, intents):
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
    if spine.missing_evidence:
        # Keep requirement-local missing list focused; surface spine gaps when weak.
        if not supported and not contradicted:
            missing.extend(spine.missing_evidence[:5])

    behavioural_count = len(supported)
    has_behaviour = behavioural_count > 0
    has_contradiction = bool(contradicted)
    has_lexical = len(lexical_hits) >= 2
    weak_lexical = len(lexical_hits) == 1
    has_diff = bool(corpus.paths_with_diff)
    symbol_only = bool(related_symbols) and not has_behaviour

    if has_contradiction and has_diff:
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.CONTRADICTS,
            certainty=EvidenceCertainty.HIGH
            if any("always" in (c.excerpt or "").lower() for c in citations)
            or len(contradicted) >= 1
            and has_diff
            else EvidenceCertainty.MEDIUM,
            explanation=(
                "Diff evidence shows behaviour that conflicts with the requirement "
                f"({', '.join(contradicted)})."
            ),
            related_paths=sorted(related_paths),
            related_symbols=sorted(related_symbols),
            supported_intents=supported,
            unsupported_intents=unsupported + contradicted,
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations,
        )

    if not has_diff and (has_lexical or weak_lexical or related_symbols):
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
            unsupported_intents=[intent.label for intent in intents] or [statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing or ["No usable diff excerpts were available."],
            limitations=limitations,
        )

    if not has_diff and not has_lexical and not related_symbols:
        return _insufficient(
            requirement,
            missing=missing or ["No usable code evidence was available for this requirement."],
            limitations=limitations,
        )

    if infra_only and (has_lexical or dep_support):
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
            unsupported_intents=[intent.label for intent in intents] or [statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations,
        )

    # Lexical overlap alone — never implements / never high certainty.
    if has_lexical and not has_behaviour and not symbol_only and not dep_support:
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.AMBIGUOUS
            if weak_lexical
            else SemanticFulfilmentClassification.RELATED_SUPPORTING,
            certainty=EvidenceCertainty.LOW,
            explanation=(
                "Shared vocabulary with the requirement was found, but no behavioural "
                "diff evidence demonstrates implementation. Lexical overlap alone is not "
                "treated as fulfilment."
            ),
            related_paths=sorted(_paths_for_tokens(corpus, lexical_hits)),
            related_symbols=sorted(related_symbols),
            supported_intents=[],
            unsupported_intents=[intent.label for intent in intents] or [statement],
            dependency_finding_ids=dep_ids,
            evidence=citations
            + [
                SemanticEvidenceCitation(
                    kind="lexical_overlap",
                    reference=requirement.requirement_id,
                    origin=ScopeEvidenceOrigin.DERIVED,
                    excerpt=", ".join(sorted(lexical_hits)[:12]),
                    requirement_id=requirement.requirement_id,
                    detail="token_overlap_only",
                )
            ],
            missing_evidence=missing
            + ["Behavioural implementation evidence was not found in available diffs."],
            limitations=limitations,
        )

    if dep_support and not has_behaviour and not symbol_only:
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.RELATED_SUPPORTING,
            certainty=EvidenceCertainty.MEDIUM
            if any(
                d.impact_effect == ImpactEffectKind.DIRECT
                for d in corpus.dependencies
                if d.finding_id in dep_ids
            )
            else EvidenceCertainty.LOW,
            explanation=(
                "Dependency or call-graph evidence relates changed code to the requirement "
                "area, but no direct behavioural fulfilment was demonstrated in diffs."
            ),
            related_paths=sorted(related_paths),
            related_symbols=sorted(related_symbols),
            supported_intents=[],
            unsupported_intents=[intent.label for intent in intents] or [statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations
            + ["A dependency relationship alone does not prove requirement fulfilment."],
        )

    if symbol_only and not has_behaviour:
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
            unsupported_intents=[intent.label for intent in intents] or [statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations,
        )

    if has_behaviour:
        if intents and unsupported and supported:
            return RequirementSemanticAssessment(
                requirement_id=requirement.requirement_id,
                statement=statement,
                source_kind=requirement.source_kind.value,
                classification=SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
                certainty=_certainty_for_behaviour(
                    supported_count=len(supported),
                    truncated=bool(corpus.truncated_paths),
                    dep_support=dep_support,
                ),
                explanation=(
                    "Diff evidence supports part of the requirement "
                    f"({', '.join(supported)}) while other intents remain unproven "
                    f"({', '.join(unsupported)})."
                ),
                related_paths=sorted(related_paths),
                related_symbols=sorted(related_symbols),
                supported_intents=supported,
                unsupported_intents=unsupported,
                dependency_finding_ids=dep_ids,
                evidence=citations,
                missing_evidence=missing,
                limitations=limitations,
            )
        if intents and not unsupported:
            certainty = _certainty_for_behaviour(
                supported_count=len(supported),
                truncated=bool(corpus.truncated_paths),
                dep_support=dep_support,
            )
            # High certainty requires behavioural evidence beyond tokens.
            if certainty == EvidenceCertainty.HIGH and not has_behaviour:
                certainty = EvidenceCertainty.MEDIUM
            return RequirementSemanticAssessment(
                requirement_id=requirement.requirement_id,
                statement=statement,
                source_kind=requirement.source_kind.value,
                classification=SemanticFulfilmentClassification.IMPLEMENTS,
                certainty=certainty,
                explanation=(
                    "Diff evidence demonstrates the required behaviour "
                    f"({', '.join(supported)})."
                    + (
                        " Direct dependency context further links the changed symbols."
                        if dep_support
                        else ""
                    )
                ),
                related_paths=sorted(related_paths),
                related_symbols=sorted(related_symbols),
                supported_intents=supported,
                unsupported_intents=[],
                dependency_finding_ids=dep_ids,
                evidence=citations,
                missing_evidence=missing,
                limitations=limitations,
            )
        # Behaviour matched generic patterns while requirement had no catalogued intents.
        return RequirementSemanticAssessment(
            requirement_id=requirement.requirement_id,
            statement=statement,
            source_kind=requirement.source_kind.value,
            classification=SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS,
            certainty=EvidenceCertainty.MEDIUM,
            explanation=(
                "Some behavioural evidence relates to the requirement statement, but the "
                "requirement could not be fully decomposed into verified intents."
            ),
            related_paths=sorted(related_paths),
            related_symbols=sorted(related_symbols),
            supported_intents=supported,
            unsupported_intents=[statement],
            dependency_finding_ids=dep_ids,
            evidence=citations,
            missing_evidence=missing,
            limitations=limitations,
        )

    # Diff present, no lexical, no behaviour, no symbols → unrelated.
    if has_diff and not has_lexical and not related_symbols and not dep_support:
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
            unsupported_intents=[intent.label for intent in intents] or [statement],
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
        supported_intents=supported,
        unsupported_intents=unsupported or [statement],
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


def _package(
    assessments: list[RequirementSemanticAssessment],
    limitations: list[str],
) -> SemanticScopeAnalysis:
    buckets: dict[SemanticFulfilmentClassification, list[str]] = {
        item: [] for item in SemanticFulfilmentClassification
    }
    for assessment in assessments:
        buckets[assessment.classification].append(assessment.requirement_id)

    overall = _overall(buckets)
    summary = SemanticScopeSummary(
        implemented_requirement_ids=buckets[SemanticFulfilmentClassification.IMPLEMENTS],
        partially_implemented_requirement_ids=buckets[
            SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS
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
        explanation=_summary_explanation(overall, buckets, len(assessments)),
    )
    return SemanticScopeAnalysis(
        overall_classification=overall,
        summary=summary,
        requirements=assessments,
        evaluated_requirement_count=len(assessments),
        limitations=list(dict.fromkeys(limitations)),
        explanation=summary.explanation,
    )


def _overall(
    buckets: dict[SemanticFulfilmentClassification, list[str]],
) -> OverallSemanticScopeClassification:
    if buckets[SemanticFulfilmentClassification.CONTRADICTS]:
        return OverallSemanticScopeClassification.CONTRADICTED
    if (
        buckets[SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE]
        and not buckets[SemanticFulfilmentClassification.IMPLEMENTS]
        and not buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS]
        and not buckets[SemanticFulfilmentClassification.RELATED_SUPPORTING]
        and not buckets[SemanticFulfilmentClassification.UNRELATED]
        and not buckets[SemanticFulfilmentClassification.AMBIGUOUS]
    ):
        return OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    if buckets[SemanticFulfilmentClassification.AMBIGUOUS] and not (
        buckets[SemanticFulfilmentClassification.IMPLEMENTS]
        or buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS]
        or buckets[SemanticFulfilmentClassification.UNRELATED]
    ):
        return OverallSemanticScopeClassification.AMBIGUOUS
    if buckets[SemanticFulfilmentClassification.IMPLEMENTS] and not (
        buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS]
        or buckets[SemanticFulfilmentClassification.UNRELATED]
        or buckets[SemanticFulfilmentClassification.RELATED_SUPPORTING]
        or buckets[SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE]
        or buckets[SemanticFulfilmentClassification.AMBIGUOUS]
    ):
        return OverallSemanticScopeClassification.FULLY_ADDRESSED
    if (
        buckets[SemanticFulfilmentClassification.RELATED_SUPPORTING]
        and not buckets[SemanticFulfilmentClassification.IMPLEMENTS]
        and not buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS]
        and not buckets[SemanticFulfilmentClassification.UNRELATED]
    ):
        return OverallSemanticScopeClassification.SUPPORTING_ONLY
    if buckets[SemanticFulfilmentClassification.UNRELATED] and not (
        buckets[SemanticFulfilmentClassification.IMPLEMENTS]
        or buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS]
        or buckets[SemanticFulfilmentClassification.RELATED_SUPPORTING]
    ):
        return OverallSemanticScopeClassification.UNSUPPORTED
    if (
        buckets[SemanticFulfilmentClassification.IMPLEMENTS]
        or buckets[SemanticFulfilmentClassification.PARTIALLY_IMPLEMENTS]
        or buckets[SemanticFulfilmentClassification.RELATED_SUPPORTING]
    ):
        return OverallSemanticScopeClassification.PARTIALLY_ADDRESSED
    if buckets[SemanticFulfilmentClassification.INSUFFICIENT_EVIDENCE]:
        return OverallSemanticScopeClassification.INSUFFICIENT_EVIDENCE
    return OverallSemanticScopeClassification.AMBIGUOUS


def _summary_explanation(
    overall: OverallSemanticScopeClassification,
    buckets: dict[SemanticFulfilmentClassification, list[str]],
    total: int,
) -> str:
    parts = [f"Evaluated {total} functional requirement(s)."]
    if buckets[SemanticFulfilmentClassification.CONTRADICTS]:
        parts.append(
            "At least one requirement is contradicted by diff evidence and is not "
            "hidden by positive results elsewhere."
        )
    parts.append(f"Overall semantic scope: {overall.value}.")
    parts.append(
        "Counts of matched requirements are not treated as implementation completeness."
    )
    return " ".join(parts)


def _requested_intents(statement: str) -> list[_Intent]:
    found = [intent for intent in _INTENTS if any(p.search(statement) for p in intent.requirement_patterns)]
    return found


def _lexical_tokens(text: str) -> set[str]:
    raw = re.findall(r"[a-zA-Z][a-zA-Z0-9_]{2,}", text.lower())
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


def _find_pattern(
    patterns: tuple[re.Pattern[str], ...],
    corpus: _CodeCorpus,
    *,
    executable_only: bool = False,
    include_tests: bool = True,
    include_corpus_fallback: bool = True,
) -> tuple[str, str] | None:
    if not patterns:
        return None
    for item in corpus.files:
        blob = item.diff_excerpt or ""
        if not blob:
            continue
        if not include_tests and _is_test_path(item.path):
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


def _symbol_supports(
    symbol: ScopeSymbolEvidence,
    intents: list[_Intent],
    lexical_hits: set[str],
) -> bool:
    name = symbol.name.lower()
    if symbol.change_kind == SymbolRevisionChangeKind.DELETED and not intents:
        return False
    for intent in intents:
        if intent.key in {"reserve", "call_reservation"} and "reserve" in name:
            return True
        # per_order_line is behavioural only — a symbol/name containing "lines"
        # is never treated as fulfilment evidence.
        if intent.key == "reject_insufficient" and any(
            token in name for token in ("error", "exception", "invalid")
        ):
            return True
        if intent.key == "expire_reservation" and "expir" in name:
            return True
        if intent.key == "seller_inventory" and "seller" in name:
            return True
        if intent.key == "validate_input" and any(
            token in name for token in ("normali", "valid", "phone", "email", "saniti")
        ):
            return True
        if intent.key == "retry_transient" and any(
            token in name for token in ("retry", "attempt", "backoff")
        ):
            return True
        if intent.key == "timeout_handling" and "timeout" in name:
            return True
        if intent.key == "persist_write" and any(
            token in name for token in ("save", "persist", "write", "update")
        ):
            return True
        if intent.key == "publish_event" and any(
            token in name for token in ("publish", "emit", "notify", "event")
        ):
            return True
        if intent.key == "auth_guard" and any(
            token in name for token in ("auth", "login", "permission")
        ):
            return True
    return bool(lexical_hits and name in lexical_hits)


def _dependency_relevant(
    dep: ScopeDependencyEvidence,
    related_paths: set[str],
    lexical_hits: set[str],
    intents: list[_Intent],
) -> bool:
    paths = {dep.impacted_path, dep.changed_path or ""}
    if related_paths & paths:
        return True
    blob = f"{dep.impacted_path} {dep.changed_path or ''} {dep.explanation}".lower()
    if lexical_hits and any(token in blob for token in lexical_hits):
        return True
    for intent in intents:
        if any(p.search(blob) for p in intent.evidence_patterns):
            return True
    return False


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
