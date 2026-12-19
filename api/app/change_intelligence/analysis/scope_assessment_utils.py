"""Shared Scope Validation assessment utilities.

Neutral helpers for package-catalogue mapping and baseline-coverage policy.
Used by the LLM judge, assessment gate, coercion, and baseline recovery.
Does not call the LLM or rewrite semantic classifications.

Phase C3 — novelty propagation
------------------------------
``RetrievedEvidenceItem.novelty`` is the canonical value. Catalogue helpers
copy that wire string into assessment catalogues; they must not remap or invent
novelty. ``fulfilment_capable`` is derived separately from novelty + kind.
Consumers (prompt, gate, resolution, recovery, dashboard) read catalogue or
package novelty; they do not recalculate EvidenceNovelty.

Phase C4.1 — shared preexisting eligibility
-------------------------------------------
``_novelty_is_confirmed_preexisting`` /
``_catalogue_entry_is_preexisting_or_supporting`` /
``_item_is_confirmed_preexisting`` / ``_baseline_item_eligible``: only
``pre_existing`` and ``unchanged`` count as preexisting; ``unknown`` never
does; kind alone never overrides novelty. Baseline proof additionally
requires a base-revision excerpt, or an unchanged excerpt that is identical
at base and head. Head-role modified bodies are not baseline evidence even
when novelty remains ``pre_existing``. Fulfilment requires
``introduced_by_pr`` plus kind/assertion rules.

Phase C5.1 / C5.3.1 — completeness signals
------------------------------------------
Selection notes surface ``retrieval_complete`` and ``baseline_complete``
separately. Packaging fail-closes both for inspection adequacy (empty terms,
no fulfilment-oriented selection when diffs exist, no eligible baseline
items). Baseline recovery omission checks prefer ``baseline_complete``.

Phase E3.4 / E3.7 — recovery omission matching
----------------------------------------------
``_omission_blocks_baseline_items`` blocks on exact covering evidence ID, or on
exact covering symbol when no selected covering twin (same symbol+path) remains,
or on ambiguous unparseable identity. Shared file path alone never invalidates
an independently identified covering item. A kind-budget twin omit of the same
symbol+path (e.g. omitted ``baseline_source`` while ``neighbour_context`` is
selected) does not clear covering proof that is still present.

Baseline already-implemented proof
----------------------------------
A single shared distinctive token/stem is not behavioural coverage.
``_package_baseline_establishes_behaviour`` requires the requested operation,
relevant state, and outcome: quantity-matched limits, return-path state
restoration, or an eligibility/status guard. Generic ``return`` / ``Returns:``
text and unrelated comparisons are not proof. Incomplete retrieval does not
become ``related_supporting`` unless inspected covering excerpts establish
that behaviour.
"""

from __future__ import annotations

import re
from typing import Any

from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
    RequirementEvidencePackage,
    RetrievedEvidenceItem,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeEvidenceOrigin,
)


_MAX_EVIDENCE_ITEMS = 500

_MAX_EXCERPT_CHARS = 4_000



_RETRIEVAL_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "onto",
    "are", "was", "were", "be", "been", "being", "must", "should", "can",
    "could", "would", "will", "has", "have", "had", "after", "before", "when",
    "where", "which", "their", "they", "them", "there", "each", "every", "all",
    "any", "not", "only", "also", "such", "than", "then", "its", "it", "a",
    "an", "of", "to", "in", "on", "is", "by", "as", "or", "at", "via",
}



def _retrieval_terms(text: str) -> set[str]:
    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    expanded = re.sub(r"[_.\\/]+", " ", expanded)
    return {
        token
        for token in re.findall(r"[a-z][a-z0-9_]{2,}", expanded.lower())
        if token not in _RETRIEVAL_STOPWORDS
    }



def _assertion_role(item: RetrievedEvidenceItem) -> str:
    """Distinguish AC-associated assertion evidence from test discovery only."""
    if item.kind != EvidenceItemKind.TEST:
        return "not_applicable"
    if (
        item.selection_reason == EvidenceSelectionReason.TEST_ASSERTION
        and item.assertions
        and not item.supporting_only
    ):
        return "relevant_assertions"
    if item.selection_reason == EvidenceSelectionReason.TEST_PATH_MATCH:
        return "discovery_only"
    if item.assertions:
        return "relevant_assertions"
    return "discovery_only"



def _canonical_package_novelty(item: RetrievedEvidenceItem) -> str:
    """Pass-through of ``RetrievedEvidenceItem.novelty`` wire value (C3).

    Does not remap, default away from ``unknown``, or invent classifications.
    """
    return item.novelty.value


_CONFIRMED_PREEXISTING_NOVELTY_VALUES = frozenset(
    {
        EvidenceNovelty.PRE_EXISTING.value,
        EvidenceNovelty.UNCHANGED.value,
    }
)


def _novelty_is_confirmed_preexisting(novelty: Any) -> bool:
    """True only for confirmed pre_existing / unchanged (C4.1).

    ``unknown``, ``introduced_by_pr``, and ``removed_by_pr`` never qualify.
    Accepts EvidenceNovelty enums or catalogue wire strings.
    """
    if novelty is None:
        return False
    if isinstance(novelty, EvidenceNovelty):
        return novelty in {
            EvidenceNovelty.PRE_EXISTING,
            EvidenceNovelty.UNCHANGED,
        }
    return str(novelty) in _CONFIRMED_PREEXISTING_NOVELTY_VALUES


def _item_is_confirmed_preexisting(item: RetrievedEvidenceItem) -> bool:
    """Package-item preexisting eligibility from canonical novelty only."""
    return _novelty_is_confirmed_preexisting(item.novelty)


def _excerpt_is_baseline_revision(
    *,
    revision_role: str | None,
    novelty: Any,
) -> bool:
    """True when an excerpt can prove behaviour existed at the base revision.

    Modified head bodies may still be labelled ``pre_existing`` because they
    contain baseline statements, but head-only text — including a PR-updated
    docstring — is not baseline proof. Unchanged excerpts are identical at
    base and head, so either revision role may be used.
    """
    role = (revision_role or "").strip().lower()
    if role == "base":
        return True
    novelty_value = novelty.value if isinstance(novelty, EvidenceNovelty) else str(novelty or "")
    return novelty_value == EvidenceNovelty.UNCHANGED.value


def _item_is_baseline_proof(item: RetrievedEvidenceItem) -> bool:
    """Confirmed preexisting excerpt that is genuinely from the base revision."""
    return _item_is_confirmed_preexisting(item) and _excerpt_is_baseline_revision(
        revision_role=item.revision_role,
        novelty=item.novelty,
    )


def _catalogue_entry_is_baseline_proof(entry: dict[str, Any] | None) -> bool:
    """Catalogue form of ``_item_is_baseline_proof``."""
    if not entry:
        return False
    if not _novelty_is_confirmed_preexisting(entry.get("novelty")):
        return False
    return _excerpt_is_baseline_revision(
        revision_role=str(entry.get("revision_role") or ""),
        novelty=entry.get("novelty"),
    )


def _catalogue_entry_is_preexisting_or_supporting(
    entry: dict[str, Any] | None,
) -> bool:
    """Catalogue row may justify related_supporting / supporting-side citations.

    Qualifies when ``supporting_only`` or novelty is confirmed pre_existing /
    unchanged. Kind alone never overrides novelty; ``unknown`` never qualifies
    as preexisting.
    """
    if not entry:
        return False
    if entry.get("supporting_only"):
        return True
    return _novelty_is_confirmed_preexisting(entry.get("novelty"))


def _item_fulfilment_capable(item: RetrievedEvidenceItem) -> bool:
    """Derived capability: may this item independently support PR fulfilment?

    Not a novelty classification. ``introduced_by_pr`` is necessary but not
    sufficient; ``unknown`` / pre_existing / unchanged / removed never qualify.
    Kind and supporting/assertion rules still apply (symbols, baseline,
    neighbours, dependencies never fulfilment-capable).
    """
    if item.supporting_only:
        return False
    if item.novelty != EvidenceNovelty.INTRODUCED_BY_PR:
        return False
    if item.kind in {
        EvidenceItemKind.DEPENDENCY,
        EvidenceItemKind.CHANGED_SYMBOL,
        EvidenceItemKind.NEIGHBOUR_CONTEXT,
        EvidenceItemKind.BASELINE_SOURCE,
    }:
        return False
    if item.kind == EvidenceItemKind.TEST:
        return bool(item.assertions)
    if item.kind == EvidenceItemKind.DIFF:
        return True
    if item.kind == EvidenceItemKind.HEAD_SOURCE:
        return True
    return False



def _catalogue_entry_from_package_item(item: RetrievedEvidenceItem) -> dict[str, Any]:
    """Build one catalogue row from a package item (C3 novelty pass-through).

    ``novelty`` is copied from the package item. ``kind`` stays a separate
    field. ``fulfilment_capable`` is derived and must not be read as novelty.
    Evidence IDs are assigned by the caller (``_package_catalogue``).
    """
    reference = item.symbol_stable_key or item.path
    assertion_role = _assertion_role(item)
    decisive = item.kind in {
        EvidenceItemKind.DIFF,
        EvidenceItemKind.HEAD_SOURCE,
    } and item.selection_reason in {
        EvidenceSelectionReason.CHANGED_DIFF_MATCH,
        EvidenceSelectionReason.HEAD_IMPLEMENTATION,
        EvidenceSelectionReason.LANGUAGE_DIFF_TEXT,
    }
    return {
        "kind": item.kind.value,
        "reference": reference,
        "path": item.path,
        "excerpt": item.excerpt if decisive else item.excerpt[:_MAX_EXCERPT_CHARS],
        "decisive": decisive,
        "origin": (
            ScopeEvidenceOrigin.INDIRECT
            if item.supporting_only
            else ScopeEvidenceOrigin.DIRECT
        ),
        "novelty": _canonical_package_novelty(item),
        "supporting_only": item.supporting_only,
        "assertions": list(item.assertions),
        "assertion_role": assertion_role,
        "selection_reason": item.selection_reason.value,
        "revision_role": item.revision_role,
        "symbol_name": item.symbol_name,
        "symbol_stable_key": item.symbol_stable_key,
        "fulfilment_capable": _item_fulfilment_capable(item),
    }



def _package_catalogue(
    package: RequirementEvidencePackage,
) -> dict[str, dict[str, Any]]:
    """Map Phase-2 package items to the validation catalogue (preserving IDs).

    Canonical novelty propagation: package item → catalogue ``novelty`` string.
    Does not invent or remap EvidenceNovelty values.
    """
    catalogue: dict[str, dict[str, Any]] = {}
    for item in package.items[:_MAX_EVIDENCE_ITEMS]:
        catalogue[item.evidence_id] = _catalogue_entry_from_package_item(item)
    return catalogue



def _package_selection_notes(
    package: RequirementEvidencePackage,
    catalogue: dict[str, dict[str, Any]],
) -> list[str]:
    notes = list(package.limitations)
    if package.omitted_evidence:
        notes.append(
            f"{len(package.omitted_evidence)} matching evidence item(s) were omitted "
            "by Phase-2 retrieval budgets; absence conclusions are not supported."
        )
    if not package.retrieval_complete:
        notes.append(
            "Phase-2 retrieval is incomplete for this requirement; do not conclude "
            "not_implemented from missing evidence alone."
        )
    if not package.baseline_complete:
        notes.append(
            "Baseline evidence is incomplete or unavailable for this requirement; "
            "missing baseline is not proof of missing current implementation, and "
            "do not conclude not_implemented from incomplete comparison evidence."
        )
    if not any(item.get("fulfilment_capable") for item in catalogue.values()):
        notes.append(
            "No fulfilment-capable package evidence (PR-introduced implementation "
            "or assertion-backed tests) is available for a non-insufficient conclusion."
        )
    test_roles = {
        item.get("assertion_role")
        for item in catalogue.values()
        if item.get("kind") == EvidenceItemKind.TEST.value
    }
    if "discovery_only" in test_roles and "relevant_assertions" not in test_roles:
        notes.append(
            "Matched tests are discovery-only (path/name/body overlap without "
            "assertions associated with this criterion); do not treat them as "
            "fulfilment proof."
        )
    return list(dict.fromkeys(notes))



# Closed-class English only. Domain nouns are never listed here.
_GENERIC_REQUIREMENT_TERMS = frozenset(
    {
        "must",
        "should",
        "can",
        "not",
        "and",
        "the",
        "for",
        "with",
        "from",
        "into",
        "when",
        "that",
        "this",
    }
)


def corpus_low_signal_terms(texts: list[str]) -> set[str]:
    """Terms that appear in at least half of the supplied texts are low-signal.

    Specificity is computed from the repository or package corpus itself.
    """
    cleaned = [text for text in texts if (text or "").strip()]
    if len(cleaned) < 2:
        return set()
    counts: dict[str, int] = {}
    for text in cleaned:
        for term in _retrieval_terms(text):
            counts[term] = counts.get(term, 0) + 1
    threshold = max(2, (len(cleaned) + 1) // 2)
    return {term for term, count in counts.items() if count >= threshold}



_BASELINE_BEHAVIOUR_MARKERS = re.compile(
    r"\b(raise|throw|return|elif|else|assert|reject|validat\w*|inactive|"
    r"active|restore|capacity|status|update|insert|delete|set)\b|"
    r"\bSET\b|\bUPDATE\b|\bINSERT\b|\bDELETE\b",
    re.I,
)


_RESTORE_CAPACITY_TERMS = frozenset(
    {
        "restore",
        "restores",
        "restored",
        "restoring",
        "capacity",
        "availability",
        "quota",
        "stock",
        "inventory",
    }
)


_RETURN_BEHAVIOUR_TERMS = frozenset(
    {
        "return",
        "returns",
        "returned",
        "returning",
    }
)


_STATE_RESTORATION_MARKERS = re.compile(
    r"(?i)(\+\s*1\b|\+=\s*1\b|\bdelta\b|available\w*|cop(?:y|ies)|quantity|"
    r"stock|inventory|quota|\bUPDATE\b|\bSET\b|status\s*=|"
    r"\breturned\b|restor\w*)"
)


def _baseline_item_eligible(item: RetrievedEvidenceItem) -> bool:
    """Confirmed base-revision excerpt for already-implemented recovery.

    C4.1: novelty must be ``pre_existing`` or ``unchanged``. ``unknown`` and
    kind-only shortcuts (including bare ``baseline_source``) do not qualify.
    Head-role excerpts of modified definitions are not baseline proof.
    """
    return _item_is_baseline_proof(item)


_LIMIT_CONSTRAINT_TERMS = frozenset(
    {
        "maximum",
        "minimum",
        "limit",
        "limits",
        "exceed",
        "exceeds",
        "exceeded",
        "beyond",
    }
)

_ORDINAL_CONSTRAINT_TERMS = frozenset(
    {
        "first",
        "second",
        "third",
        "fourth",
        "fifth",
        "sixth",
        "seventh",
        "eighth",
        "ninth",
        "tenth",
    }
)

_ORDINAL_CONSTRAINT_RE = re.compile(
    r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\b",
    re.I,
)

_REJECTION_OUTCOME_TERMS = frozenset(
    {
        "reject",
        "rejects",
        "rejected",
        "rejecting",
        "deny",
        "denied",
        "forbid",
        "forbidden",
    }
)

_STATUS_GUARD_TERMS = frozenset(
    {
        "inactive",
        "active",
        "enabled",
        "disabled",
        "suspended",
        "blocked",
        "eligible",
        "eligibility",
        "status",
    }
)

_STRUCTURAL_BODY_TERMS = frozenset(
    {
        "return",
        "returns",
        "returned",
        "args",
        "raises",
        "yields",
    }
)

_COMPLETION_OPERATION_RE = re.compile(
    r"(?i)\b(restore|restored|restores|release|released|releases|"
    r"complete|completed|completing|returned)\b"
)

_STATUS_GUARD_RE = re.compile(
    r"(?i)(\bif\b|\belif\b).{0,80}\b(status|active|inactive|enabled|"
    r"disabled|eligible|suspended|blocked)\b|"
    r"\b(status|active|inactive|enabled|disabled|eligible)\b.{0,40}"
    r"(==|!=|is\s+not|is\s+)|"
    r"\braise\b.{0,60}\b(inactive|disabled|ineligible|forbidden)\w*"
)

_REJECTION_ACTION_RE = re.compile(
    r"(?i)\b(raise|reject|deny|forbid|blocked|cannot|unable)\b"
)


def _statement_has_limit_constraint(statement: str) -> bool:
    """True when the requirement states a quantified maximum, minimum, or ordinal."""
    text = statement or ""
    if _retrieval_terms(text) & _LIMIT_CONSTRAINT_TERMS:
        return True
    if re.search(r"\d+", text):
        return True
    return bool(_ORDINAL_CONSTRAINT_RE.search(text))


_LIMIT_IDENTIFIER_RE = re.compile(
    r"\b(?:MAX|MIN|LIMIT)_[A-Z0-9_]+\b|\b(?:max|min|limit)_[A-Za-z0-9_]+\b"
)

# Numeric or named bounds in guards. Python return annotations such as ``->``
# and unrelated literals such as ``delta=-1`` are not limit evidence.
_LIMIT_GUARD_RE = re.compile(
    r"(?:>=|<=|(?<![-<>=])>(?!=)|(?<![<>=])<(?!=))\s*"
    r"(?:\d+|[A-Za-z_][A-Za-z0-9_]*)"
    r"|\b(?:max|min|limit)\s*\("
    r"|\blen\s*\([^)]*\)\s*(?:>=|<=|>|<)",
    flags=re.I,
)

_COMPARISON_OPERAND_RE = re.compile(
    r"(?P<left>[^\n]{0,120}?)\s*(?:>=|<=|(?<![-<>=])>(?!=)|(?<![<>=])<(?!=)|==|!=)\s*"
    r"(?P<right>\d+|[A-Za-z_][A-Za-z0-9_\.]*)",
    flags=re.I,
)


def _term_matches_evidence(term: str, evidence_terms: set[str]) -> bool:
    """True when ``term`` matches an evidence token or a conservative stem."""
    if not term or not evidence_terms:
        return False
    if term in evidence_terms:
        return True
    if len(term) < 3:
        return False
    for hay in evidence_terms:
        if len(hay) < 3:
            continue
        if term.startswith(hay) or hay.startswith(term):
            return True
    return False


def _matched_distinctive_terms(
    distinctive: set[str], evidence_terms: set[str]
) -> set[str]:
    return {
        term
        for term in distinctive
        if _term_matches_evidence(term, evidence_terms)
    }


def _statement_quantity_terms(statement: str) -> set[str]:
    """Counted-quantity context for a limit requirement.

    Limit/ordinal/rejection words name the constraint, not the quantity being
    counted. Remaining distinctive terms identify the requested quantity.
    """
    distinctive = _requirement_distinctive_terms(statement)
    quantity = (
        distinctive
        - _LIMIT_CONSTRAINT_TERMS
        - _ORDINAL_CONSTRAINT_TERMS
        - _REJECTION_OUTCOME_TERMS
        - _STRUCTURAL_BODY_TERMS
    )
    return quantity or (distinctive - _LIMIT_CONSTRAINT_TERMS) or distinctive


def _comparison_operand_terms(excerpt: str) -> list[set[str]]:
    operands: list[set[str]] = []
    for match in _COMPARISON_OPERAND_RE.finditer(excerpt or ""):
        left = match.group("left") or ""
        right = match.group("right") or ""
        terms = _retrieval_terms(f"{left} {right}")
        if terms:
            operands.append(terms)
    for match in _LIMIT_IDENTIFIER_RE.finditer(excerpt or ""):
        terms = _retrieval_terms(match.group(0).replace("_", " "))
        if terms:
            operands.append(terms)
    return operands


def _excerpt_shows_limit_constraint(
    excerpt: str, statement: str = ""
) -> bool:
    """True when an excerpt constrains the requirement's counted quantity.

    Unrelated comparisons such as emptiness, sign, or stock-range checks are
    not proof of a different quantified maximum. Type annotations and
    incidental integers are also not limit evidence.
    """
    text = excerpt or ""
    if not text.strip():
        return False
    has_bound = bool(
        _LIMIT_IDENTIFIER_RE.search(text)
        or _LIMIT_GUARD_RE.search(text)
        or (
            (_retrieval_terms(text) & _LIMIT_CONSTRAINT_TERMS)
            and re.search(r"(?<![\w.])\d+", text)
        )
    )
    if not has_bound:
        return False
    if not (statement or "").strip():
        # Without a requirement, only named limits or count/len guards qualify.
        return bool(
            _LIMIT_IDENTIFIER_RE.search(text)
            or re.search(r"\blen\s*\([^)]*\)\s*(?:>=|<=|>|<)", text)
        )
    quantity_terms = _statement_quantity_terms(statement)
    if not quantity_terms:
        return False
    for operand_terms in _comparison_operand_terms(text):
        if _matched_distinctive_terms(quantity_terms, operand_terms):
            return True
    return False


def _excerpt_body_terms(excerpt: str, *, symbol_name: str | None = None) -> set[str]:
    """Retrieval terms from excerpt behaviour, excluding the definition signature."""
    lines = (excerpt or "").splitlines()
    body_lines: list[str] = []
    skipped_signature = False
    for line in lines:
        stripped = line.strip()
        if not skipped_signature and (
            stripped.startswith(("def ", "async def ", "function ", "fn "))
            or stripped.startswith("@")
        ):
            if stripped.startswith(("def ", "async def ", "function ", "fn ")):
                skipped_signature = True
            continue
        body_lines.append(line)
    terms = _retrieval_terms("\n".join(body_lines) if body_lines else excerpt)
    if symbol_name:
        terms -= _retrieval_terms(symbol_name)
    return terms


def _coverage_body_terms(excerpt: str, *, symbol_name: str | None = None) -> set[str]:
    """Body terms used for behavioural coverage, ignoring structural return text."""
    lines = (excerpt or "").splitlines()
    kept: list[str] = []
    skipped_signature = False
    for line in lines:
        stripped = line.strip()
        if not skipped_signature and (
            stripped.startswith(("def ", "async def ", "function ", "fn "))
            or stripped.startswith("@")
        ):
            if stripped.startswith(("def ", "async def ", "function ", "fn ")):
                skipped_signature = True
            continue
        lowered = stripped.lower().strip("\"'")
        if lowered.startswith(("returns:", "return:", "args:", "raises:", "yields:")):
            continue
        if re.match(r"^(return|returns)\b", lowered):
            continue
        kept.append(line)
    terms = _retrieval_terms("\n".join(kept) if kept else "")
    terms -= _STRUCTURAL_BODY_TERMS
    if symbol_name:
        terms -= _retrieval_terms(symbol_name) & _STRUCTURAL_BODY_TERMS
    return terms


def _requirement_distinctive_terms(
    requirement_statement: str,
    *,
    package: RequirementEvidencePackage | None = None,
    expected_behaviour: str = "",
) -> set[str]:
    requirement_terms = _retrieval_terms(
        requirement_statement or (package.statement if package is not None else "")
    )
    if expected_behaviour:
        requirement_terms |= _retrieval_terms(expected_behaviour)
    # Specificity is measured on evidence excerpts, not on the requirement
    # statement itself. Repeating the statement would mark every requirement
    # word as common.
    corpus: list[str] = []
    if package is not None:
        baseline_excerpts = [
            item.excerpt or ""
            for item in package.items
            if _baseline_item_eligible(item)
        ]
        corpus.extend(baseline_excerpts or [item.excerpt or "" for item in package.items])
    distinctive = (
        requirement_terms
        - _GENERIC_REQUIREMENT_TERMS
        - corpus_low_signal_terms(corpus)
    )
    rare = _rare_requirement_terms(distinctive or requirement_terms, package)
    return rare or distinctive or requirement_terms


def _rare_requirement_terms(
    terms: set[str],
    package: RequirementEvidencePackage | None,
) -> set[str]:
    """Keep requirement terms that are uncommon in this package's excerpts.

    Document frequency is counted on the package itself. Terms that appear in
    more than a third of excerpts are low-signal for covering decisions.
    """
    if not terms or package is None:
        return set(terms)
    baseline_items = [item for item in package.items if _baseline_item_eligible(item)]
    source_items = baseline_items or list(package.items)
    if len(source_items) < 2:
        return set(terms)
    docs = [
        _retrieval_terms(
            f"{item.excerpt or ''} {item.symbol_name or ''} {item.path or ''}"
        )
        for item in source_items
    ]
    ceiling = max(1, len(docs) // 3)
    return {
        term
        for term in terms
        if sum(1 for doc in docs if term in doc) <= ceiling
    }


def _requirement_needs_restoration(statement: str, distinctive: set[str]) -> bool:
    restore_needed = bool(distinctive & _RESTORE_CAPACITY_TERMS) or any(
        token.startswith("restor") for token in distinctive
    )
    return_needed = bool(distinctive & _RETURN_BEHAVIOUR_TERMS) or any(
        token.startswith("return") for token in distinctive
    )
    statement_terms = _retrieval_terms(statement)
    return restore_needed or (
        return_needed
        and bool(statement_terms & {"capacity", "availability", "restore", "restores"})
    )


def _requirement_needs_status_guard(statement: str, distinctive: set[str]) -> bool:
    if _statement_has_limit_constraint(statement):
        return False
    if distinctive & {"inactive", "disabled", "suspended", "blocked", "ineligible"}:
        return True
    text = (statement or "").lower()
    return bool(
        re.search(r"\b(must not|cannot|can't|may not)\b", text)
        and (distinctive & _STATUS_GUARD_TERMS)
    )


def _excerpt_shows_return_state_restoration(
    excerpt: str, *, symbol_name: str | None
) -> bool:
    """True when an excerpt completes an operation and restores state.

    A generic Python ``return`` / ``Returns:`` line is not restoration proof.
    """
    text = excerpt or ""
    if len(text.strip()) < 40:
        return False
    if not _BASELINE_BEHAVIOUR_MARKERS.search(text):
        return False
    if not _STATE_RESTORATION_MARKERS.search(text):
        return False
    completion = bool(_COMPLETION_OPERATION_RE.search(text))
    name = (symbol_name or "").lower()
    named_completion = bool(
        name and any(token in name for token in ("return", "restore", "release"))
    ) or bool(
        re.search(
            r"(?i)\b(def|async\s+def|function|fun|fn)\s+\w*(return|restore|release)\w*",
            text,
        )
    )
    state_write = bool(
        re.search(
            r"(?i)(\bUPDATE\b|\bSET\b|status\s*=|\bdelta\b|\+\s*1\b|\+=\s*1\b|"
            r"restor\w*|available\w*\s*=)",
            text,
        )
    )
    if not state_write:
        return False
    return completion or named_completion


def _excerpt_shows_status_guard(
    excerpt: str, distinctive: set[str], *, symbol_name: str | None = None
) -> bool:
    """True when an excerpt enforces an eligibility/status guard."""
    text = excerpt or ""
    if not _STATUS_GUARD_RE.search(text) or not _REJECTION_ACTION_RE.search(text):
        return False
    body_terms = _coverage_body_terms(text, symbol_name=symbol_name)
    body_terms |= _retrieval_terms(text)
    state_terms = {
        term
        for term in distinctive
        if term in _STATUS_GUARD_TERMS or term.startswith("inactiv")
    } or (distinctive & _STATUS_GUARD_TERMS)
    if not state_terms:
        state_terms = {"inactive", "active", "status"}
    return bool(_matched_distinctive_terms(state_terms, body_terms))


def _distinctive_terms_overlap(
    distinctive: set[str], evidence_terms: set[str]
) -> bool:
    """Any distinctive token/stem overlap. Discovery only — not behavioural proof."""
    return bool(_matched_distinctive_terms(distinctive, evidence_terms))


def _distinctive_terms_covered(
    distinctive: set[str], evidence_terms: set[str]
) -> bool:
    """True when every distinctive term is present, allowing conservative stems.

    A single shared word or stem is not behavioural coverage when the
    requirement has more than one distinctive term.
    """
    if not distinctive:
        return False
    matched = _matched_distinctive_terms(distinctive, evidence_terms)
    if len(distinctive) == 1:
        return bool(matched)
    return matched == distinctive


def _item_contributes_behaviour(
    item: RetrievedEvidenceItem,
    *,
    statement: str,
    distinctive: set[str],
) -> bool:
    excerpt = (item.excerpt or "").strip()
    if len(excerpt) < 40:
        return False
    if not _BASELINE_BEHAVIOUR_MARKERS.search(excerpt):
        return False
    body_terms = _coverage_body_terms(excerpt, symbol_name=item.symbol_name)
    # Requirement-type heuristics may flag a package; they do not decide
    # whether an excerpt contributes behaviour. The LLM judge decides labels.
    matched = _matched_distinctive_terms(distinctive, body_terms)
    if len(distinctive) <= 1:
        return bool(matched)
    return len(matched) >= 2 or matched == distinctive


def _covering_baseline_items(
    package: RequirementEvidencePackage,
    distinctive: set[str],
    *,
    statement: str = "",
) -> list[RetrievedEvidenceItem]:
    """Baseline excerpts that contribute the requested behaviour, not names alone."""
    requirement = statement or (package.statement if package is not None else "")
    required = _package_specific_terms(distinctive, package)
    covering: list[RetrievedEvidenceItem] = []
    for item in package.items:
        if not _baseline_item_eligible(item):
            continue
        body_terms = _coverage_body_terms(item.excerpt or "", symbol_name=item.symbol_name)
        if required and _matched_distinctive_terms(required, body_terms) != required:
            continue
        if _item_contributes_behaviour(
            item, statement=requirement, distinctive=distinctive
        ):
            covering.append(item)
    return covering


def _package_specific_terms(
    terms: set[str],
    package: RequirementEvidencePackage,
) -> set[str]:
    """Requirement terms with the lowest document frequency in this package."""
    if not terms or not package.items:
        return set(terms)
    baseline_items = [item for item in package.items if _baseline_item_eligible(item)]
    source_items = baseline_items or list(package.items)
    docs = [
        _retrieval_terms(f"{item.excerpt or ''} {item.symbol_name or ''}")
        for item in source_items
    ]
    freqs = {term: sum(1 for doc in docs if term in doc) for term in terms}
    absent = {term for term, freq in freqs.items() if freq == 0}
    if absent:
        # A requirement term that appears in no package excerpt cannot be
        # treated as established by overlap on more common terms.
        return absent
    lowest = min(freqs.values())
    return {term for term, freq in freqs.items() if freq == lowest}


def _covering_establishes_requirement(
    covering: list[RetrievedEvidenceItem],
    *,
    statement: str,
    distinctive: set[str],
) -> bool:
    """True when covering excerpts establish operation, state, and outcome."""
    if not covering:
        return False
    combined: set[str] = set()
    excerpts = []
    for item in covering:
        excerpts.append(item.excerpt or "")
        combined |= _coverage_body_terms(
            item.excerpt or "", symbol_name=item.symbol_name
        )
        combined |= _retrieval_terms(item.excerpt or "")
    blob = "\n".join(excerpts)

    # Limit, restoration, and status heuristics are recorded as flags only.
    _ = (_requirement_needs_restoration, _statement_has_limit_constraint, _requirement_needs_status_guard)

    specific = {term for term in distinctive if term}
    if specific and not _matched_distinctive_terms(specific, combined):
        # The rarest requirement terms must appear. Common overlap alone is not proof.
        missing_specific = specific - _matched_distinctive_terms(specific, combined)
        if missing_specific == specific:
            return False
    if _distinctive_terms_covered(distinctive, combined):
        return True
    # Multi-term requirements still need more than one shared token.
    return len(_matched_distinctive_terms(distinctive, combined)) >= 2 and bool(
        _REJECTION_ACTION_RE.search(blob) or _BASELINE_BEHAVIOUR_MARKERS.search(blob)
    )


def _parse_omitted_evidence_fields(omit: str) -> dict[str, str]:
    """Parse packaging omission notes into lowercased field values.

    Typical form:
    ``requirement=...; type=neighbour_context; path=app/loans.py; symbol=list_loans; omission=kind_budget``
    """
    fields: dict[str, str] = {}
    for part in omit.split(";"):
        chunk = part.strip()
        if not chunk or "=" not in chunk:
            continue
        key, _, value = chunk.partition("=")
        key_norm = key.strip().casefold()
        value_norm = value.strip().casefold()
        if key_norm and value_norm:
            fields[key_norm] = value_norm
    return fields


def _omission_is_baseline_or_neighbour(text: str) -> bool:
    """True when an omission note concerns baseline/neighbour package kinds."""
    return any(
        token in text
        for token in (
            "baseline_source",
            "neighbour_context",
            "baseline",
            "neighbour",
        )
    )


def _covering_has_selected_symbol_path_twin(
    covering: list[RetrievedEvidenceItem],
    *,
    symbol: str,
    path: str | None,
) -> bool:
    """True when covering still includes selected evidence for ``symbol`` (+ ``path``).

    E3.7 twin exemption: omitted baseline/neighbour of the same symbol and path
    must not invalidate covering proof that remains selected. When ``path`` is
    provided, both symbol and path must match a covering item.
    """
    for item in covering:
        item_symbol = (item.symbol_name or "").casefold()
        if item_symbol != symbol:
            continue
        if path and (item.path or "").casefold() != path:
            continue
        return True
    return False


def _omission_blocks_baseline_items(
    package: RequirementEvidencePackage,
    covering: list[RetrievedEvidenceItem],
) -> bool:
    """True when omitted/decisive gaps affect the covering baseline items.

    Matching priority (E3.4 / E3.7):
    1. Exact evidence ID match → block.
    2. Exact relevant symbol match → block **only when** no selected covering
       item remains for that symbol and path (twin baseline/neighbour kind-
       budget drops of the same symbol+path do **not** block).
    3. Shared file path alone → do **not** block an independently identified
       covering item (unrelated omitted neighbours on the same path are OK).
    4. Ambiguous identity (cannot tell whether the omission conflicts) →
       fail-closed block.

    Unrelated package omissions (other symbols, non-decisive supporting noise)
    must not block recovery for independently provable baseline behaviour.
    """
    # C5.1: prefer the explicit baseline_complete flag; keep limitation phrases.
    if not package.baseline_complete:
        return True
    if any(
        "baseline" in note.lower() and "not available" in note.lower()
        for note in package.limitations
    ):
        return True
    if not package.omitted_evidence:
        return False

    covering_ids = {
        item.evidence_id.casefold()
        for item in covering
        if item.evidence_id and item.evidence_id.strip()
    }
    covering_symbols = {
        item.symbol_name.casefold()
        for item in covering
        if item.symbol_name and item.symbol_name.strip()
    }
    if not covering_ids and not covering_symbols:
        # No precise covering identity — any baseline/neighbour omission is
        # ambiguous relative to the covering set.
        return any(
            _omission_is_baseline_or_neighbour(omit.casefold())
            for omit in package.omitted_evidence
        )

    for omit in package.omitted_evidence:
        text = omit.casefold()
        if not _omission_is_baseline_or_neighbour(text):
            continue

        fields = _parse_omitted_evidence_fields(omit)
        omit_id = fields.get("evidence_id") or fields.get("id")
        omit_symbol = fields.get("symbol")
        omit_path = fields.get("path")
        structured = bool(
            fields.get("type")
            or omit_path
            or omit_symbol
            or omit_id
        )

        # 1. Exact evidence ID match.
        if omit_id and omit_id in covering_ids:
            return True
        for evidence_id in covering_ids:
            # Allow notes that embed the id without an evidence_id= field.
            if re.search(rf"(?<![\w.-]){re.escape(evidence_id)}(?![\w.-])", text):
                return True

        # 2. Exact relevant symbol match (ignore placeholder "-").
        if omit_symbol and omit_symbol != "-":
            if omit_symbol not in covering_symbols:
                # Precise different symbol → shared path alone must not block.
                continue
            # E3.7: same symbol+path still selected in covering → twin omit, OK.
            if _covering_has_selected_symbol_path_twin(
                covering, symbol=omit_symbol, path=omit_path
            ):
                continue
            # Symbol conflicts with covering but no selected twin at that path.
            return True

        # 3. Structured omission with no conflicting id/symbol (path-only or
        # symbol=-): shared file path alone does not invalidate covering items.
        if structured:
            continue

        # 4. Ambiguous — cannot determine whether the omission conflicts.
        return True
    return False


def _package_baseline_establishes_behaviour(
    package: RequirementEvidencePackage,
    requirement_statement: str,
    *,
    expected_behaviour: str = "",
) -> list[RetrievedEvidenceItem]:
    """Return covering baseline items when requirement-scoped evidence is sufficient.

    Completeness is evaluated against the covering baseline items for *this*
    requirement — unrelated extraction warnings elsewhere do not automatically
    invalidate an independently provable baseline conclusion. Incomplete
    retrieval does not become already-implemented unless the inspected covering
    excerpts establish the requested operation, state, and outcome.
    """
    statement = requirement_statement or (package.statement if package is not None else "")
    # Facets come from the requirement statement. LLM paraphrases must not add
    # extra required tokens that hide otherwise sufficient baseline proof.
    distinctive = _requirement_distinctive_terms(
        statement,
        package=package,
    )
    if expected_behaviour and not distinctive:
        distinctive = _requirement_distinctive_terms(
            statement,
            package=package,
            expected_behaviour=expected_behaviour,
        )
    if not distinctive:
        return []
    covering = _covering_baseline_items(package, distinctive, statement=statement)
    if not covering:
        return []
    if _omission_blocks_baseline_items(package, covering):
        return []
    if not _covering_establishes_requirement(
        covering, statement=statement, distinctive=distinctive
    ):
        # Incomplete or weak retrieval stays unknown; it is not already-implemented.
        return []
    return covering

