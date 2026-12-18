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
does; kind alone never overrides novelty. Fulfilment requires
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
    "customer", "customers", "product", "products", "item", "items", "operation",
    "operations", "function", "functionality", "relevant", "related", "support",
    "experience", "existing", "correctly", "safely",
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
    return {
        "kind": item.kind.value,
        "reference": reference,
        "path": item.path,
        "excerpt": item.excerpt[:_MAX_EXCERPT_CHARS],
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



# Structural/stopword terms only. Behaviour verbs (return, borrow, validate,
# restore, reject, …) stay distinctive so baseline coverage can match real code.
_GENERIC_REQUIREMENT_TERMS = frozenset(
    {
        "member",
        "members",
        "user",
        "users",
        "book",
        "books",
        "item",
        "items",
        "request",
        "requests",
        "system",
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
        "able",
        "allow",
        "allows",
    }
)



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
    """Confirmed pre-existing / unchanged excerpt for already-implemented recovery.

    C4.1: novelty must be ``pre_existing`` or ``unchanged``. ``unknown`` and
    kind-only shortcuts (including bare ``baseline_source``) do not qualify.
    """
    return _item_is_confirmed_preexisting(item)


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
    distinctive = requirement_terms - _GENERIC_REQUIREMENT_TERMS
    return distinctive or requirement_terms


def _excerpt_shows_return_state_restoration(
    excerpt: str, *, symbol_name: str | None
) -> bool:
    """True when an excerpt shows return-path state restoration (not names alone)."""
    text = excerpt or ""
    if len(text.strip()) < 40:
        return False
    if not _BASELINE_BEHAVIOUR_MARKERS.search(text):
        return False
    if not _STATE_RESTORATION_MARKERS.search(text):
        return False
    name = (symbol_name or "").lower()
    if name and any(token in name for token in ("return", "restore", "release")):
        return True
    # Definition text itself names a return/restore path.
    return bool(
        re.search(
            r"(?i)\b(def|async\s+def|function|fun|fn)\s+\w*(return|restore|release)\w*",
            text,
        )
    )


def _distinctive_terms_covered(
    distinctive: set[str], evidence_terms: set[str]
) -> bool:
    """Match distinctive tokens allowing short stems (e.g. maximum ↔ max)."""
    if distinctive & evidence_terms:
        return True
    for needle in distinctive:
        for hay in evidence_terms:
            if len(needle) < 3 or len(hay) < 3:
                continue
            if needle.startswith(hay) or hay.startswith(needle):
                return True
    return False


def _covering_baseline_items(
    package: RequirementEvidencePackage,
    distinctive: set[str],
) -> list[RetrievedEvidenceItem]:
    """Baseline excerpts whose *body* covers distinctive behaviour (not names alone)."""
    covering: list[RetrievedEvidenceItem] = []
    restore_needed = bool(distinctive & _RESTORE_CAPACITY_TERMS) or any(
        token.startswith("restor") for token in distinctive
    )
    return_needed = bool(distinctive & _RETURN_BEHAVIOUR_TERMS) or any(
        token.startswith("return") for token in distinctive
    )
    for item in package.items:
        if not _baseline_item_eligible(item):
            continue
        excerpt = (item.excerpt or "").strip()
        if len(excerpt) < 40:
            continue
        excerpt_terms = _retrieval_terms(excerpt)
        lexical_hit = _distinctive_terms_covered(distinctive, excerpt_terms)
        behavioural_hit = False
        if (restore_needed or return_needed) and not lexical_hit:
            # Requirement language ("restore capacity") often does not appear
            # verbatim in code; accept return-path excerpts that show state
            # restoration markers together with behaviour markers.
            behavioural_hit = _excerpt_shows_return_state_restoration(
                excerpt, symbol_name=item.symbol_name
            )
        if not lexical_hit and not behavioural_hit:
            continue
        if not _BASELINE_BEHAVIOUR_MARKERS.search(excerpt):
            continue
        covering.append(item)
    return covering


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
    invalidate an independently provable baseline conclusion.
    """
    distinctive = _requirement_distinctive_terms(
        requirement_statement,
        package=package,
        expected_behaviour=expected_behaviour,
    )
    if not distinctive:
        return []
    covering = _covering_baseline_items(package, distinctive)
    if not covering:
        return []
    if _omission_blocks_baseline_items(package, covering):
        return []
    # Require that covering excerpts collectively address the distinctive set;
    # a single weak lexical hit across unrelated helpers is not enough.
    combined: set[str] = set()
    for item in covering:
        combined |= _retrieval_terms(item.excerpt or "")
    if _distinctive_terms_covered(distinctive, combined):
        return covering
    restore_needed = bool(distinctive & _RESTORE_CAPACITY_TERMS) or any(
        token.startswith("restor") for token in distinctive
    )
    return_needed = bool(distinctive & _RETURN_BEHAVIOUR_TERMS) or any(
        token.startswith("return") for token in distinctive
    )
    if (restore_needed or return_needed) and all(
        _excerpt_shows_return_state_restoration(
            item.excerpt or "", symbol_name=item.symbol_name
        )
        for item in covering
    ):
        # Code rarely repeats requirement phrasing ("restore capacity"); return-
        # path state restoration in covering excerpts is sufficient.
        return covering
    return []

