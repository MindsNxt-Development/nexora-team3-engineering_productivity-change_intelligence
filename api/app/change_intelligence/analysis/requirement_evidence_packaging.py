"""Requirement evidence packaging — per-AC packages, budgets, and sharing.

Assembles Phase-2 requirement evidence packages from diffs, snapshots, symbols,
dependencies, tests, and behaviour links. Uses windowing helpers for excerpts.
Does not classify fulfilment or call the LLM.

Phase C5.3.1 — completeness (inspection adequacy)
-------------------------------------------------
``retrieval_complete`` / ``baseline_complete`` are fail-closed inspection
signals, not “no budget drops only”. Windowing / ``_to_item`` excerpt caps may
still drop lines inside a selected item; the pipeline cannot reliably tell
decision-relevant truncation from harmless clipping, so those cases are **not**
auto-flagged as decisive omissions (documented residual risk).

Phase C5.3.2.1 / C5.3.2.3 — changed-path inspection ledger
----------------------------------------------------------
Per-requirement bookkeeping records mechanical outcomes for each PR changed
path during diff evaluation / budget selection. Unresolved paths and paths
with only inadequate outcomes (``no_diff_body`` / ``excerpt_empty`` without a
content-bearing result) fail-close ``retrieval_complete``. Explicit
``no_term_overlap`` after scoring usable diff content does **not** by itself
make retrieval incomplete (residual lexical false-complete risk). ``selected`` /
``budget_omitted`` are recorded only for DIFF candidates. Sharing must not
treat another requirement's evidence as local path inspection.

Phase C5.3.3.1 — intra-file omission bookkeeping
------------------------------------------------
Definition multi-hit selection, window/region omissions, and ``_to_item``
clipping are recorded into package ``limitations`` via
``_IntraFileOmissionNotes``. These do **not** automatically fail-close
``retrieval_complete`` (omission ≠ relevance).

Phase D1.2 — structured inspection diagnostics
----------------------------------------------
Packaging snapshots ledger inadequate paths and intra-file event counters onto
``RequirementEvidencePackage.inspection_diagnostics`` (path list capped at 20;
count is total). Completeness flags stay top-level and are not recalculated
from diagnostics. Limitation prose is preserved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.change_intelligence.analysis.repository_intelligence import (
    classify_file_role,
    detect_language_for_path,
    language_capability,
)
from app.change_intelligence.analysis.requirement_evidence_windowing import (
    _IntraFileOmissionNotes,
    _behaviour_relevance_score,
    _changed_definition_region,
    _definition_novelty,
    _definition_scoped_excerpt,
    _extract_named_definition,
    _iter_code_lines,
    _iter_definition_names,
    _line_range,
    _normalize_code,
    _prefer_relevant_definition_window,
    _relevant_diff_excerpt,
    _relevant_excerpt,
    _score_blob,
    retrieval_terms,
)
from app.change_intelligence.analysis.scope_assessment_utils import (
    _baseline_item_eligible,
    _item_fulfilment_capable,
    _package_baseline_establishes_behaviour,
)
from app.change_intelligence.schemas.analysis import RequirementKind, RequirementSourceKind
from app.change_intelligence.schemas.repository_impact import SymbolRevisionChangeKind
from app.change_intelligence.schemas.repository_intelligence import (
    LanguageAnalysisCapability,
    RepositoryFileRole,
    RepositoryIntelligence,
)
from app.change_intelligence.schemas.requirement_evidence import (
    EvidenceItemKind,
    EvidenceNovelty,
    EvidenceSelectionReason,
    RequirementEvidencePackage,
    RequirementInspectionDiagnostics,
    RetrievedEvidenceItem,
)
from app.change_intelligence.schemas.scope_evidence import (
    ScopeDependencyEvidence,
    ScopeFileEvidence,
    ScopeRequirementEvidence,
    ScopeSymbolEvidence,
    ScopeTaskEvidence,
)


# Configurable retrieval budgets (overridable via RetrievalLimits).
_DEFAULT_MAX_DIFFS = 8

_DEFAULT_MAX_BASELINE = 4

_DEFAULT_MAX_HEAD = 4

_DEFAULT_MAX_SYMBOLS = 6

_DEFAULT_MAX_DEPENDENCIES = 4

_DEFAULT_MAX_TESTS = 4

_DEFAULT_MAX_NEIGHBOURS = 6

_DEFAULT_MAX_EXCERPT_CHARS = 1_800

_DEFAULT_MAX_PACKAGE_CHARS = 14_000

_DEFAULT_MAX_ASSERTIONS = 8

_DEFAULT_MAX_BEHAVIOUR_LINKS = 8


# Language-agnostic call / definition heuristics (not a runtime call graph).
_CALL_NAME_RE = re.compile(
    r"(?<![\w.])([A-Za-z_][A-Za-z0-9_]{2,})\s*\("
)

_ATTR_CALL_RE = re.compile(
    r"\.([A-Za-z_][A-Za-z0-9_]{2,})\s*\("
)

_STATE_WRITE_RE = re.compile(
    r"\.([A-Za-z_][A-Za-z0-9_]{2,})\s*="
)

_STATE_READ_RE = re.compile(
    r"\.([A-Za-z_][A-Za-z0-9_]{2,})\s*(?:==|!=|=|in\b|not\s+in\b)"
)

# SQL / mapping-style field tokens (column writes and equality filters).
_SQL_SET_RE = re.compile(
    r"(?i)\bSET\s+([A-Za-z_][A-Za-z0-9_]{1,})\s*="
)

_SQL_SET_ITEM_RE = re.compile(
    r"(?i)(?:^|,)\s*([A-Za-z_][A-Za-z0-9_]{1,})\s*="
)

_SQL_WHERE_EQ_RE = re.compile(
    r"(?i)\b([A-Za-z_][A-Za-z0-9_]{1,})\s*=\s*(?:'[^']*'|\"[^\"]*\"|\?|:\w+|\d+)"
)

_MAPPING_WRITE_RE = re.compile(
    r"""\[['\"]([A-Za-z_][A-Za-z0-9_]{1,})['\"]\]\s*="""
)

_MAPPING_READ_RE = re.compile(
    r"""\[['\"]([A-Za-z_][A-Za-z0-9_]{1,})['\"]\]"""
)

_GENERIC_STATE_NOISE = frozenset(
    {
        "self",
        "cls",
        "id",
        "pk",
        "uid",
        "uuid",
        "name",
        "type",
        "value",
        "data",
        "item",
        "items",
        "args",
        "kwargs",
        "count",
        "index",
        "result",
        "error",
        "message",
        "true",
        "false",
        "none",
        "null",
    }
)

_SPECULATIVE_STATE_SUFFIXES = ("_id", "_ids", "_at", "_on", "_by", "_to", "_from")



def _is_usable_state_token(token: str) -> bool:
    if not token or token in _GENERIC_STATE_NOISE:
        return False
    if token.endswith(_SPECULATIVE_STATE_SUFFIXES):
        return False
    return True

_CALL_NOISE = frozenset(
    {
        "if",
        "for",
        "while",
        "switch",
        "catch",
        "return",
        "yield",
        "await",
        "print",
        "len",
        "str",
        "int",
        "float",
        "bool",
        "list",
        "dict",
        "set",
        "tuple",
        "type",
        "super",
        "isinstance",
        "issubclass",
        "enumerate",
        "range",
        "sorted",
        "min",
        "max",
        "sum",
        "open",
        "format",
        "getattr",
        "setattr",
        "hasattr",
        "append",
        "extend",
        "insert",
        "remove",
        "pop",
        "clear",
        "setdefault",
        "update",
        "keys",
        "values",
        "items",
        "add",
        "discard",
        "Exception",
        "ValueError",
        "TypeError",
        "KeyError",
        "assert",
        "expect",
        "describe",
        "test",
        "it",
    }
)


_CONTEXT_ONLY = {
    RequirementSourceKind.ASSIGNMENT.value,
    RequirementSourceKind.PROJECT.value,
    RequirementSourceKind.REPOSITORY_ASSOCIATION.value,
    RequirementSourceKind.DEPENDENCY.value,
}


_ASSERT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*assert\b.+$", re.I | re.M),
    re.compile(r"^\s*self\.assert\w+\s*\(.+$", re.I | re.M),
    re.compile(r"^\s*expect\s*\(.+$", re.I | re.M),
    re.compile(r"^\s*.+\.to(?:Be|Equal|Equal|Throw|Contain|HaveBeenCalled|Match).+$", re.I | re.M),
    # pytest.raises / unittest fail helpers — still assertion evidence, not test names.
    re.compile(r"^\s*with\s+pytest\.raises\b.+$", re.I | re.M),
    re.compile(r"^\s*pytest\.raises\s*\(.+$", re.I | re.M),
    re.compile(r"^\s*self\.fail\s*\(.+$", re.I | re.M),
)

@dataclass
class RetrievalLimits:
    max_diffs: int = _DEFAULT_MAX_DIFFS
    max_baseline: int = _DEFAULT_MAX_BASELINE
    max_head: int = _DEFAULT_MAX_HEAD
    max_symbols: int = _DEFAULT_MAX_SYMBOLS
    max_dependencies: int = _DEFAULT_MAX_DEPENDENCIES
    max_tests: int = _DEFAULT_MAX_TESTS
    max_neighbours: int = _DEFAULT_MAX_NEIGHBOURS
    max_excerpt_chars: int = _DEFAULT_MAX_EXCERPT_CHARS
    max_package_chars: int = _DEFAULT_MAX_PACKAGE_CHARS
    max_assertions: int = _DEFAULT_MAX_ASSERTIONS


# Mechanical changed-path inspection outcomes (C5.3.2.1 / C5.3.2.3). Internal only.
_PATH_OUTCOME_TERM_SCORED = "term_scored"
_PATH_OUTCOME_NO_TERM_OVERLAP = "no_term_overlap"
_PATH_OUTCOME_NO_DIFF_BODY = "no_diff_body"
_PATH_OUTCOME_EXCERPT_EMPTY = "excerpt_empty"
_PATH_OUTCOME_CANDIDATE_CREATED = "candidate_created"
_PATH_OUTCOME_SELECTED = "selected"
_PATH_OUTCOME_BUDGET_OMITTED = "budget_omitted"
# D1.2: wire list cap; inadequate_changed_path_count remains the full total.
_INADEQUATE_CHANGED_PATH_LIST_CAP = 20

# Outcomes that establish usable diff content was evaluated or extracted.
# ``no_term_overlap`` = scored usable content, lexical miss (not incomplete alone).
# ``candidate_created`` / DIFF selected|omitted = excerpt produced a candidate.
_PATH_CONTENT_BEARING_OUTCOMES = frozenset(
    {
        _PATH_OUTCOME_NO_TERM_OVERLAP,
        _PATH_OUTCOME_CANDIDATE_CREATED,
        _PATH_OUTCOME_SELECTED,
        _PATH_OUTCOME_BUDGET_OMITTED,
    }
)


class _ChangedPathLedger:
    """Per-requirement ledger of changed-path inspection outcomes.

    Tracks evaluation of the PR ``files`` list through diff retrieval and
    DIFF budget selection. Does not score requirement coverage. A non-empty
    outcome set is not automatically adequate inspection (C5.3.2.3).
    """

    def __init__(self, changed_paths: list[str]) -> None:
        self._outcomes: dict[str, set[str]] = {
            path: set() for path in dict.fromkeys(changed_paths)
        }

    def __contains__(self, path: str) -> bool:
        return path in self._outcomes

    def record(self, path: str, outcome: str) -> None:
        bucket = self._outcomes.get(path)
        if bucket is None:
            return
        bucket.add(outcome)

    def unresolved_paths(self) -> list[str]:
        """Paths never given any evaluation outcome (inspection gap)."""
        return [path for path, outcomes in self._outcomes.items() if not outcomes]

    def inadequate_inspection_paths(self) -> list[str]:
        """Paths with no content-bearing diff inspection result (C5.3.2.3).

        Includes never-evaluated paths and paths whose only outcomes are
        availability/extraction failures (``no_diff_body``, ``excerpt_empty``)
        without ``no_term_overlap`` or a created/selected DIFF candidate.
        """
        inadequate: list[str] = []
        for path, outcomes in self._outcomes.items():
            if not outcomes:
                inadequate.append(path)
                continue
            if outcomes & _PATH_CONTENT_BEARING_OUTCOMES:
                continue
            inadequate.append(path)
        return inadequate

    def summary_limitation(self, *, requirement_id: str) -> str | None:
        inadequate = self.inadequate_inspection_paths()
        if not inadequate:
            return None
        preview = ", ".join(inadequate[:5])
        suffix = "..." if len(inadequate) > 5 else ""
        return (
            f"Changed-path diff inspection inadequate for requirement="
            f"{requirement_id}; {len(inadequate)} path(s) lack usable "
            f"diff-content evaluation ({preview}{suffix}); retrieval is "
            f"incomplete. Lexical no_term_overlap alone is not treated as "
            f"inadequate; unavailable diffs / empty excerpts are."
        )


@dataclass
class _Candidate:
    kind: EvidenceItemKind
    path: str
    revision_role: str
    excerpt: str
    selection_reason: EvidenceSelectionReason
    selection_explanation: str
    novelty: EvidenceNovelty
    score: int
    supporting_only: bool = False
    symbol_name: str | None = None
    symbol_stable_key: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    assertions: list[str] = field(default_factory=list)
    language: str | None = None
    language_capability: str | None = None
    # Prefer kept under kind/char budgets (priority callees / state-linked baseline).
    protected: bool = False



def inspected_content_paths(
    base_content: dict[str, str | None] | None,
    head_content: dict[str, str | None] | None = None,
) -> set[str]:
    """Paths whose contents were actually retrieved, not merely inventoried."""
    inspected: set[str] = set()
    for mapping in (base_content or {}, head_content or {}):
        for path, body in mapping.items():
            if isinstance(body, str) and body.strip():
                inspected.add(path.replace("\\", "/").lstrip("./"))
    return inspected


def baseline_candidate_inspection_complete(
    *,
    inventory_paths: list[str] | None,
    inspected_paths: set[str],
    changed_paths: list[str] | None = None,
) -> bool:
    """True only when every eligible baseline source file has inspected content."""
    if not inventory_paths:
        return False
    changed = {
        path.replace("\\", "/").lstrip("./")
        for path in (changed_paths or [])
        if path
    }
    inspected = {
        path.replace("\\", "/").lstrip("./")
        for path in inspected_paths
        if path
    }
    eligible = []
    for raw in inventory_paths:
        path = (raw or "").replace("\\", "/").lstrip("./")
        if not path or path in changed:
            continue
        if classify_file_role(path) != RepositoryFileRole.SOURCE:
            continue
        eligible.append(path)
    if not eligible:
        return True
    return all(path in inspected for path in eligible)


def extract_assertions(text: str, *, limit: int = _DEFAULT_MAX_ASSERTIONS) -> list[str]:
    """Extract assertion-like lines from test source; names alone are ignored."""
    found: list[str] = []
    for pattern in _ASSERT_PATTERNS:
        for match in pattern.finditer(text):
            line = " ".join(match.group(0).strip().split())
            if line and line not in found:
                found.append(line[:300])
            if len(found) >= limit:
                return found
    return found



def relevant_assertions(
    assertions: list[str],
    terms: set[str],
    *,
    limit: int = _DEFAULT_MAX_ASSERTIONS,
) -> list[str]:
    """Keep assertions that share vocabulary with the acceptance criterion.

    Unrelated assertion lines in a matched test file are not treated as proof
    for this criterion. When ``terms`` is empty, return no relevant assertions
    (discovery alone cannot prove behaviour).
    """
    if not assertions:
        return []
    if not terms:
        return []
    selected: list[str] = []
    for line in assertions:
        line_terms = retrieval_terms(line)
        if line_terms & terms:
            selected.append(line)
        if len(selected) >= limit:
            break
    return selected



def build_requirement_evidence_packages(
    *,
    task: ScopeTaskEvidence | None,
    files: list[ScopeFileEvidence],
    symbols: list[ScopeSymbolEvidence],
    dependencies: list[ScopeDependencyEvidence],
    base_content: dict[str, str | None] | None = None,
    head_content: dict[str, str | None] | None = None,
    repository_intelligence: RepositoryIntelligence | None = None,
    limits: RetrievalLimits | None = None,
    inventory_paths: list[str] | None = None,
    inventory_completeness: str | None = None,
) -> list[RequirementEvidencePackage]:
    """Assemble one retrieval package per functional requirement."""
    budgets = limits or RetrievalLimits()
    base_map = dict(base_content or {})
    head_map = dict(head_content or {})
    requirements = _functional_requirements(task)
    if not requirements:
        return []

    packages: list[RequirementEvidencePackage] = []
    for requirement in requirements:
        packages.append(
            _package_for_requirement(
                requirement,
                files=files,
                symbols=symbols,
                dependencies=dependencies,
                base_map=base_map,
                head_map=head_map,
                intelligence=repository_intelligence,
                limits=budgets,
                inventory_paths=inventory_paths,
                inventory_completeness=inventory_completeness,
            )
        )
    # Related acceptance criteria that already touch the same changed paths must
    # share fulfilment-capable PR diffs / introduced symbols so assessments are
    # not made from contradictory term-sliced excerpts of the same change.
    return _share_cross_requirement_evidence(packages, limits=budgets)



def _functional_requirements(
    task: ScopeTaskEvidence | None,
) -> list[ScopeRequirementEvidence]:
    if task is None:
        return []
    functional = [
        req
        for req in task.requirements
        if req.kind in {RequirementKind.EXPLICIT, RequirementKind.DERIVED}
        and req.source_kind.value not in _CONTEXT_ONLY
    ]
    # Prefer acceptance criteria; then inferred task requirements; else other
    # explicit functional fields. Never silently treat empty AC as zero work.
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



def _package_for_requirement(
    requirement: ScopeRequirementEvidence,
    *,
    files: list[ScopeFileEvidence],
    symbols: list[ScopeSymbolEvidence],
    dependencies: list[ScopeDependencyEvidence],
    base_map: dict[str, str | None],
    head_map: dict[str, str | None],
    intelligence: RepositoryIntelligence | None,
    limits: RetrievalLimits,
    inventory_paths: list[str] | None = None,
    inventory_completeness: str | None = None,
) -> RequirementEvidencePackage:
    terms = retrieval_terms(requirement.statement)
    limitations: list[str] = []
    omitted: list[str] = []

    if not terms:
        limitations.append(
            "Requirement statement produced no usable retrieval terms; "
            "repository evidence inspection is incomplete for this requirement."
        )

    if not base_map:
        limitations.append(
            "Baseline (base-revision) snapshots were not available; novelty of "
            "retrieved behaviour cannot be confirmed against the base branch."
        )

    capability_notes = _capability_limitations(intelligence, files, head_map, base_map)
    limitations.extend(capability_notes)

    # C5.3.2.1: bookkeep this requirement's PR changed paths only (not shared).
    path_ledger = _ChangedPathLedger([item.path for item in files])
    # C5.3.3.1: intra-file definition/window/truncation bookkeeping (limitations).
    intra_file_notes = _IntraFileOmissionNotes()

    candidates: list[_Candidate] = []
    candidates.extend(
        _diff_candidates(
            files,
            terms,
            intelligence=intelligence,
            limits=limits,
            symbols=symbols,
            path_ledger=path_ledger,
            omission_notes=intra_file_notes,
        )
    )
    candidates.extend(
        _symbol_candidates(symbols, terms, limits=limits)
    )
    candidates.extend(
        _decisive_changed_bodies(symbols, files, head_map)
    )
    candidates.extend(
        _snapshot_candidates(
            paths=_candidate_paths(
                files,
                symbols,
                dependencies,
                terms,
                base_map=base_map,
                head_map=head_map,
            ),
            terms=terms,
            base_map=base_map,
            head_map=head_map,
            files=files,
            intelligence=intelligence,
            limits=limits,
            omission_notes=intra_file_notes,
        )
    )
    selected_paths = {item.path for item in candidates if item.score > 0}
    candidates.extend(
        _dependency_candidates(
            dependencies, terms, selected_paths=selected_paths, limits=limits
        )
    )
    # Follow calls, state writes/reads, and unchanged helpers that participate
    # in the same behaviour chain as selected diffs/symbols/dependencies.
    candidates.extend(
        _behaviour_link_candidates(
            seed_candidates=list(candidates),
            dependencies=dependencies,
            symbols=symbols,
            files=files,
            terms=terms,
            base_map=base_map,
            head_map=head_map,
            intelligence=intelligence,
            limits=limits,
            omission_notes=intra_file_notes,
        )
    )
    candidates.extend(
        _test_candidates(
            base_map=base_map,
            head_map=head_map,
            files=files,
            terms=terms,
            intelligence=intelligence,
            limits=limits,
            omission_notes=intra_file_notes,
        )
    )

    ranked = sorted(
        candidates,
        key=lambda item: (
            -int(item.protected),
            -item.score,
            item.supporting_only,
            item.path,
            item.kind.value,
        ),
    )
    selected, kind_omitted, char_omitted, decisive_omitted = _apply_budgets(
        ranked, limits, path_ledger=path_ledger
    )
    req_id = requirement.requirement_id
    for note in kind_omitted:
        omitted.append(f"requirement={req_id}; {note}")
    for note in char_omitted:
        omitted.append(f"requirement={req_id}; {note}")
    ledger_gap_note = path_ledger.summary_limitation(requirement_id=req_id)
    if ledger_gap_note is not None:
        limitations.append(ledger_gap_note)

    if any(item.kind == EvidenceItemKind.DIFF for item in selected) is False and files:
        limitations.append(
            "No changed-diff excerpt matched this requirement's retrieval terms; "
            "direct PR implementation evidence may be absent from the selection."
        )
    if any(
        (item.language_capability or "") == "diff_text_only"
        for item in selected
    ):
        limitations.append(
            "Structural symbol and import parsing is unavailable for at least "
            "one changed language; hunks and surrounding lines were used."
        )
    from app.change_intelligence.analysis.scope_assessment_utils import (
        _requirement_needs_restoration,
        _requirement_needs_status_guard,
        _statement_has_limit_constraint,
    )

    statement = requirement.statement
    if _statement_has_limit_constraint(statement):
        limitations.append(
            "Requirement-type flag: quantified constraint. This flag does not decide the label."
        )
    if _requirement_needs_restoration(statement, set()):
        limitations.append(
            "Requirement-type flag: restoration. This flag does not decide the label."
        )
    if _requirement_needs_status_guard(statement, set()):
        limitations.append(
            "Requirement-type flag: status guard. This flag does not decide the label."
        )

    test_selected = [item for item in selected if item.kind == EvidenceItemKind.TEST]
    if test_selected:
        assertion_backed = [
            item
            for item in test_selected
            if item.selection_reason == EvidenceSelectionReason.TEST_ASSERTION
            and item.assertions
        ]
        discovery_only = [
            item
            for item in test_selected
            if item.selection_reason == EvidenceSelectionReason.TEST_PATH_MATCH
            or not item.assertions
        ]
        if discovery_only and not assertion_backed:
            limitations.append(
                "Test files matched this requirement by path or body terms, but no "
                "assertions relevant to the expected behaviour were extracted; test "
                "names and paths alone are not treated as fulfilment proof."
            )
        elif discovery_only:
            limitations.append(
                "Some matched tests lack assertions relevant to this acceptance "
                "criterion; only assertion-bearing items are fulfilment-capable."
            )

    items = [
        _to_item(
            index,
            candidate,
            limits=limits,
            omission_notes=intra_file_notes,
        )
        for index, candidate in enumerate(selected, start=1)
    ]
    limitations.extend(intra_file_notes.limitation_lines())
    direct = sum(1 for item in items if not item.supporting_only)
    supporting = sum(1 for item in items if item.supporting_only)

    # C5.1 / C5.3.1: retrieval vs baseline completeness are independent
    # inspection-adequacy signals (not “no budget drops” alone).
    baseline_unavailable = any(
        "baseline" in note.lower() and "not available" in note.lower()
        for note in limitations
    )
    fulfilment_oriented = any(_item_fulfilment_capable(item) for item in items)
    terms_usable = bool(terms)
    # Changed files present but no PR fulfilment-oriented selection → discovery
    # did not adequately inspect implementation evidence for this requirement.
    # Empty packages with *no* changed files are not assumed incomplete here.
    changed_files_without_fulfilment = bool(files) and not fulfilment_oriented
    if changed_files_without_fulfilment:
        limitations.append(
            "Changed files are present, but no fulfilment-oriented evidence "
            "(PR-introduced implementation or assertion-backed tests) was "
            "selected for this requirement; retrieval is incomplete."
        )
    # Empty terms already recorded above; C5.3.1 fail-closes the flag.
    # C5.3.2.1 / C5.3.2.3: unresolved paths and paths with only inadequate
    # outcomes (no_diff_body / excerpt_empty without content-bearing result)
    # fail-close. Explicit no_term_overlap after scoring usable content does
    # not by itself make retrieval incomplete (residual lexical risk).
    inadequate_paths = path_ledger.inadequate_inspection_paths()
    inadequate_path_inspection = bool(inadequate_paths)
    retrieval_complete = (
        not decisive_omitted
        and terms_usable
        and not changed_files_without_fulfilment
        and not inadequate_path_inspection
    )

    usable_baseline = any(_baseline_item_eligible(item) for item in items)
    if not base_map or baseline_unavailable:
        baseline_complete = False
    elif not usable_baseline:
        baseline_complete = False
        limitations.append(
            "Baseline snapshots were available, but no usable confirmed "
            "pre-existing/unchanged baseline evidence was selected for this "
            "requirement; baseline inspection is incomplete."
        )
    else:
        baseline_complete = True

    changed_paths = [item.path for item in files]
    inspected_paths = inspected_content_paths(base_map, head_map)
    pr_change_inspection_complete = bool(files) and not inadequate_path_inspection
    inventory_complete = (inventory_completeness or "").strip().lower() in {
        "complete",
        "inventorycompleteness.complete",
    }
    if not inventory_paths or not inventory_complete:
        baseline_candidates_complete: bool | None = False
    else:
        baseline_candidates_complete = baseline_candidate_inspection_complete(
            inventory_paths=inventory_paths,
            inspected_paths=inspected_paths,
            changed_paths=changed_paths,
        )

    explanation = (
        f"Retrieved {len(items)} evidence item(s) for requirement "
        f"'{requirement.requirement_id}' ({direct} direct, {supporting} supporting)."
    )
    if omitted:
        explanation += f" {len(omitted)} matching item(s) were omitted by budgets."

    # D1.2: persist ledger + intra-file counters exactly (no reinterpretation).
    # Path list is capped; count remains the full inadequate total.
    inspection_diagnostics = RequirementInspectionDiagnostics(
        inadequate_changed_path_count=len(inadequate_paths),
        inadequate_changed_paths=list(
            inadequate_paths[:_INADEQUATE_CHANGED_PATH_LIST_CAP]
        ),
        definitions_discovered=intra_file_notes.definitions_discovered,
        definitions_term_matching=intra_file_notes.definitions_term_matching,
        definitions_selected=intra_file_notes.definitions_selected,
        definitions_term_matching_unselected=(
            intra_file_notes.definitions_term_matching_unselected
        ),
        window_regions_omitted=intra_file_notes.window_regions_omitted,
        changed_regions_compressed=intra_file_notes.changed_regions_compressed,
        relevant_excerpt_omissions=intra_file_notes.relevant_excerpt_omissions,
        to_item_clips=intra_file_notes.to_item_clips,
    )

    package = RequirementEvidencePackage(
        requirement_id=requirement.requirement_id,
        statement=requirement.statement,
        source_kind=requirement.source_kind.value,
        items=items,
        omitted_evidence=list(dict.fromkeys(omitted)),
        limitations=list(dict.fromkeys(limitations)),
        retrieval_complete=retrieval_complete,
        baseline_complete=baseline_complete,
        pr_change_inspection_complete=pr_change_inspection_complete,
        baseline_candidate_inspection_complete=baseline_candidates_complete,
        behavioural_covering_found=False,
        changed_content_complete=_changed_content_complete(
            files, symbols, head_map, items
        ),
        context_omitted=any(
            "neighbour" in note or "baseline" in note for note in omitted
        ),
        inspection_diagnostics=inspection_diagnostics,
        direct_evidence_count=direct,
        supporting_evidence_count=supporting,
        explanation=explanation,
    )
    covering_found = bool(
        _package_baseline_establishes_behaviour(package, requirement.statement)
    )
    return package.model_copy(update={"behavioural_covering_found": covering_found})



def _diff_candidates(
    files: list[ScopeFileEvidence],
    terms: set[str],
    *,
    intelligence: RepositoryIntelligence | None,
    limits: RetrievalLimits,
    symbols: list[ScopeSymbolEvidence] | None = None,
    path_ledger: _ChangedPathLedger | None = None,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> list[_Candidate]:
    results: list[_Candidate] = []
    symbols_by_path: dict[str, list[ScopeSymbolEvidence]] = {}
    for symbol in symbols or []:
        symbols_by_path.setdefault(symbol.file_path, []).append(symbol)
    for item in files:
        if not item.diff_available or not item.diff_excerpt:
            if path_ledger is not None:
                path_ledger.record(item.path, _PATH_OUTCOME_NO_DIFF_BODY)
            continue
        path_symbols = symbols_by_path.get(item.path, [])
        symbol_blob = " ".join(
            f"{symbol.name} {symbol.qualname or ''} {symbol.explanation}"
            for symbol in path_symbols
        )
        score = _score_blob(f"{item.path}\n{item.diff_excerpt}\n{symbol_blob}", terms)
        # Independent AC packaging: a changed file that hosts PR-introduced
        # symbols still contributes a focused diff even when statement terms
        # are sparse, so criteria do not rely on accidental cross-AC sharing.
        introduced_symbols = [
            symbol
            for symbol in path_symbols
            if symbol.change_kind
            in {
                SymbolRevisionChangeKind.ADDED,
                SymbolRevisionChangeKind.MODIFIED,
            }
        ]
        if score <= 0 and terms and introduced_symbols:
            symbol_score = _score_blob(symbol_blob, terms)
            if symbol_score > 0:
                # Statement terms hit changed symbol vocabulary on this path.
                score = symbol_score + 4
            elif _score_blob(item.path, terms) > 0:
                score = 2
        # Term matching was performed against this path's diff/symbol blob.
        if path_ledger is not None:
            path_ledger.record(item.path, _PATH_OUTCOME_TERM_SCORED)
        inspected_without_overlap = bool(score <= 0 and terms)
        if inspected_without_overlap:
            if path_ledger is not None:
                path_ledger.record(item.path, _PATH_OUTCOME_NO_TERM_OVERLAP)
            # Keep a supporting inspectable diff so unrelated / insufficient
            # assessments can cite the actual PR change. This is not
            # fulfilment-capable evidence.
            score = 1
        elif score <= 0 and not terms:
            score = 1
        language, capability = _language_meta(item.path, intelligence)
        excerpt_terms = terms | {
            token
            for symbol in introduced_symbols
            for token in retrieval_terms(symbol.name)
        }
        raw_diff = item.diff_excerpt or ""
        if raw_diff.strip() and len(raw_diff) <= max(limits.max_package_chars // 2, 4000):
            # The changed hunk is decisive. Keep the full inspected diff when it
            # fits, rather than a term window that can drop the changed lines.
            excerpt = raw_diff
        else:
            excerpt = _relevant_diff_excerpt(
                raw_diff,
                excerpt_terms,
                limits.max_excerpt_chars,
                omission_notes=omission_notes,
            )
        if not excerpt:
            if path_ledger is not None:
                path_ledger.record(item.path, _PATH_OUTCOME_EXCERPT_EMPTY)
            continue
        reason = EvidenceSelectionReason.CHANGED_DIFF_MATCH
        if capability == LanguageAnalysisCapability.DIFF_TEXT_ONLY.value:
            reason = EvidenceSelectionReason.LANGUAGE_DIFF_TEXT
        results.append(
            _Candidate(
                kind=EvidenceItemKind.DIFF,
                path=item.path,
                revision_role="diff",
                excerpt=excerpt,
                selection_reason=reason,
                selection_explanation=(
                    "Inspected changed-file diff did not match requirement "
                    "retrieval terms; retained as PR-change evidence only."
                    if inspected_without_overlap
                    else (
                        "Changed-file diff matched requirement retrieval terms; "
                        "added hunks are preferred so related criteria share the "
                        "same PR-introduced implementation evidence."
                        if reason == EvidenceSelectionReason.CHANGED_DIFF_MATCH
                        else "Diff-text language evidence matched requirement terms "
                        "(no structural AST analysis for this language)."
                    )
                ),
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                score=score + (0 if inspected_without_overlap else 28),
                language=language,
                language_capability=capability,
                supporting_only=inspected_without_overlap,
            )
        )
        if path_ledger is not None:
            path_ledger.record(item.path, _PATH_OUTCOME_CANDIDATE_CREATED)
    return results



def _changed_content_complete(
    files: list[ScopeFileEvidence],
    symbols: list[ScopeSymbolEvidence],
    head_map: dict[str, str | None],
    items: list[RetrievedEvidenceItem],
) -> bool:
    """True when every changed diff and full changed-function body is packaged."""
    excerpts = "\n".join(item.excerpt or "" for item in items)
    for file in files:
        diff = (file.diff_excerpt or "").strip()
        if diff and diff[:80] not in excerpts and not any(
            item.kind == EvidenceItemKind.DIFF and item.path == file.path
            for item in items
        ):
            return False
    changed_paths = {item.path for item in files}
    for symbol in symbols:
        if symbol.file_path not in changed_paths:
            continue
        if symbol.change_kind not in {
            SymbolRevisionChangeKind.ADDED,
            SymbolRevisionChangeKind.MODIFIED,
        }:
            continue
        body = head_map.get(symbol.file_path)
        if not isinstance(body, str):
            continue
        block = _definition_block(body, (symbol.qualname or symbol.name).split(".")[-1])
        if block and block not in excerpts:
            return False
        if block:
            for callee in _collect_call_names([block]):
                callee_block = _definition_block(body, callee)
                if callee_block and callee_block not in excerpts:
                    return False
    return True


def _definition_block(body: str, name: str) -> str:
    """Return the full definition named ``name`` from source text.

    Python and brace languages are both handled from the text itself. When no
    definition boundary is found, the surrounding lines are returned.
    """
    lines = body.splitlines()
    start = None
    pattern = re.compile(
        rf"^(\s*)(?:async\s+)?(?:def|function|func|fn)\s+{re.escape(name)}\b"
        rf"|^\s*(?:export\s+)?(?:async\s+)?function\s+{re.escape(name)}\b"
        rf"|^\s*(?:public|private|protected)?\s*{re.escape(name)}\s*\("
    )
    for index, line in enumerate(lines):
        if pattern.search(line):
            start = index
            break
    if start is None:
        return ""
    indent = len(lines[start]) - len(lines[start].lstrip(" "))
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if line.strip() and (len(line) - len(line.lstrip(" "))) <= indent and not line.lstrip().startswith((")", "]", "}")):
            break
        block.append(line)
    return "\n".join(block).strip()


def _decisive_changed_bodies(
    symbols: list[ScopeSymbolEvidence],
    files: list[ScopeFileEvidence],
    head_map: dict[str, str | None],
) -> list[_Candidate]:
    """Always package full changed-function bodies and same-file callees."""
    changed_paths = {item.path for item in files}
    results: list[_Candidate] = []
    seen: set[tuple[str, str]] = set()
    changed_symbols = [
        symbol
        for symbol in symbols
        if symbol.file_path in changed_paths
        and symbol.change_kind
        in {SymbolRevisionChangeKind.ADDED, SymbolRevisionChangeKind.MODIFIED}
    ]
    for symbol in changed_symbols:
        body = head_map.get(symbol.file_path)
        if not isinstance(body, str):
            continue
        short = (symbol.qualname or symbol.name).split(".")[-1]
        excerpt = _definition_block(body, short)
        if not excerpt:
            continue
        key = (symbol.file_path, short)
        if key in seen:
            continue
        seen.add(key)
        results.append(
            _Candidate(
                kind=EvidenceItemKind.HEAD_SOURCE,
                path=symbol.file_path,
                revision_role="head",
                excerpt=excerpt,
                selection_reason=EvidenceSelectionReason.HEAD_IMPLEMENTATION,
                selection_explanation=(
                    "Full head definition of a changed function, retained as "
                    "decisive pull-request evidence."
                ),
                novelty=EvidenceNovelty.INTRODUCED_BY_PR,
                score=100,
                symbol_name=short,
                protected=True,
            )
        )
        for callee in _collect_call_names([excerpt]):
            callee_excerpt = _definition_block(body, callee)
            callee_key = (symbol.file_path, callee)
            if not callee_excerpt or callee_key in seen:
                continue
            seen.add(callee_key)
            results.append(
                _Candidate(
                    kind=EvidenceItemKind.HEAD_SOURCE,
                    path=symbol.file_path,
                    revision_role="head",
                    excerpt=callee_excerpt,
                    selection_reason=EvidenceSelectionReason.HEAD_IMPLEMENTATION,
                    selection_explanation=(
                        "Full same-file function called by a changed function."
                    ),
                    novelty=EvidenceNovelty.UNCHANGED,
                    score=90,
                    symbol_name=callee,
                    protected=True,
                    supporting_only=True,
                )
            )
    return results


def _symbol_candidates(
    symbols: list[ScopeSymbolEvidence],
    terms: set[str],
    *,
    limits: RetrievalLimits,
) -> list[_Candidate]:
    results: list[_Candidate] = []
    for symbol in symbols:
        blob = f"{symbol.name} {symbol.qualname or ''} {symbol.file_path} {symbol.explanation}"
        score = _score_blob(blob, terms)
        if score <= 0 and terms:
            continue
        if score <= 0 and not terms:
            score = 1
        novelty = _symbol_novelty(symbol.change_kind)
        results.append(
            _Candidate(
                kind=EvidenceItemKind.CHANGED_SYMBOL,
                path=symbol.file_path,
                revision_role="diff",
                excerpt=(
                    f"{symbol.change_kind.value} {symbol.kind} "
                    f"{symbol.qualname or symbol.name}: {symbol.explanation}"
                )[: limits.max_excerpt_chars],
                selection_reason=EvidenceSelectionReason.SYMBOL_CHANGE,
                selection_explanation=(
                    "Changed symbol name/path overlapped requirement retrieval terms."
                ),
                novelty=novelty,
                score=score + 10,
                symbol_name=symbol.qualname or symbol.name,
                symbol_stable_key=symbol.stable_key,
                language=detect_language_for_path(symbol.file_path),
                language_capability=language_capability(
                    detect_language_for_path(symbol.file_path) or "unknown"
                ).value,
            )
        )
    return results



def _snapshot_candidates(
    *,
    paths: list[str],
    terms: set[str],
    base_map: dict[str, str | None],
    head_map: dict[str, str | None],
    files: list[ScopeFileEvidence],
    intelligence: RepositoryIntelligence | None,
    limits: RetrievalLimits,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> list[_Candidate]:
    changed = {item.path for item in files}
    results: list[_Candidate] = []
    for path in paths:
        if classify_file_role(path) == RepositoryFileRole.TEST:
            continue
        language, capability = _language_meta(path, intelligence)
        base_body = base_map.get(path)
        head_body = head_map.get(path)

        if isinstance(base_body, str) and base_body.strip():
            score = _score_blob(f"{path}\n{base_body}", terms)
            if score > 0 or (not terms and path in changed):
                excerpt, matched_symbol, def_novelty = _definition_scoped_excerpt(
                    path=path,
                    body=base_body,
                    peer_body=head_body if isinstance(head_body, str) else None,
                    terms=terms,
                    changed_paths=changed,
                    max_chars=limits.max_excerpt_chars,
                    prefer_revision="base",
                    omission_notes=omission_notes,
                )
                if not excerpt:
                    excerpt = _relevant_excerpt(
                        base_body,
                        terms,
                        limits.max_excerpt_chars,
                        omission_notes=omission_notes,
                    )
                    matched_symbol = None
                    def_novelty = None
                if excerpt:
                    novelty = def_novelty or EvidenceNovelty.PRE_EXISTING
                    if def_novelty is None and path not in changed and head_body == base_body:
                        novelty = EvidenceNovelty.UNCHANGED
                    results.append(
                        _Candidate(
                            kind=EvidenceItemKind.BASELINE_SOURCE,
                            path=path,
                            revision_role="base",
                            excerpt=excerpt,
                            selection_reason=EvidenceSelectionReason.BASELINE_IMPLEMENTATION,
                            selection_explanation=(
                                "Base-revision source matched requirement terms "
                                "(pre-existing implementation context"
                                + (
                                    f"; definition '{matched_symbol}' compared to head"
                                    if matched_symbol
                                    else ""
                                )
                                + ")."
                            ),
                            novelty=novelty,
                            score=score + (5 if path in changed else 0),
                            symbol_name=matched_symbol,
                            language=language,
                            language_capability=capability,
                        )
                    )
        elif path in changed:
            # Path changed in PR but baseline missing — never treat this as proof
            # that baseline behaviour is absent elsewhere.
            results.append(
                _Candidate(
                    kind=EvidenceItemKind.BASELINE_SOURCE,
                    path=path,
                    revision_role="base",
                    excerpt="[baseline snapshot unavailable for this path]",
                    selection_reason=EvidenceSelectionReason.BASELINE_IMPLEMENTATION,
                    selection_explanation=(
                        "Changed path has no usable base-revision snapshot; "
                        "absence of a changed-file baseline excerpt is not proof "
                        "that related baseline behaviour is missing."
                    ),
                    novelty=EvidenceNovelty.UNKNOWN,
                    score=1,
                    language=language,
                    language_capability=capability,
                )
            )

        if isinstance(head_body, str) and head_body.strip():
            score = _score_blob(f"{path}\n{head_body}", terms)
            if score > 0 or (not terms and path in changed):
                excerpt, matched_symbol, def_novelty = _definition_scoped_excerpt(
                    path=path,
                    body=head_body,
                    peer_body=base_body if isinstance(base_body, str) else None,
                    terms=terms,
                    changed_paths=changed,
                    max_chars=limits.max_excerpt_chars,
                    prefer_revision="head",
                    omission_notes=omission_notes,
                )
                if not excerpt:
                    excerpt = _relevant_excerpt(
                        head_body,
                        terms,
                        limits.max_excerpt_chars,
                        omission_notes=omission_notes,
                    )
                    matched_symbol = None
                    def_novelty = None
                if excerpt:
                    novelty = def_novelty or _head_novelty(
                        path, base_body, head_body, changed
                    )
                    results.append(
                        _Candidate(
                            kind=EvidenceItemKind.HEAD_SOURCE,
                            path=path,
                            revision_role="head",
                            excerpt=excerpt,
                            selection_reason=EvidenceSelectionReason.HEAD_IMPLEMENTATION,
                            selection_explanation=(
                                "Head-revision source matched requirement terms"
                                + (
                                    f"; definition '{matched_symbol}' novelty "
                                    f"{novelty.value}"
                                    if matched_symbol
                                    else ""
                                )
                                + "."
                            ),
                            novelty=novelty,
                            score=score + (8 if path in changed else 0),
                            symbol_name=matched_symbol,
                            language=language,
                            language_capability=capability,
                        )
                    )
    return results



def _dependency_candidates(
    dependencies: list[ScopeDependencyEvidence],
    terms: set[str],
    *,
    selected_paths: set[str],
    limits: RetrievalLimits,
) -> list[_Candidate]:
    results: list[_Candidate] = []
    for dep in dependencies:
        paths = {dep.impacted_path, dep.changed_path or ""}
        blob = f"{dep.impacted_path} {dep.changed_path or ''} {dep.explanation}"
        score = _score_blob(blob, terms)
        linked = bool(selected_paths & paths)
        if score <= 0 and not linked:
            continue
        results.append(
            _Candidate(
                kind=EvidenceItemKind.DEPENDENCY,
                path=dep.impacted_path,
                revision_role="n/a",
                excerpt=f"{dep.relationship_kind.value}: {dep.explanation}"[
                    : limits.max_excerpt_chars
                ],
                selection_reason=EvidenceSelectionReason.DEPENDENCY_SUPPORTING,
                selection_explanation=(
                    "Dependency/call-chain relation linked to requirement-related "
                    "paths; supporting context only — not proof of fulfilment."
                ),
                novelty=EvidenceNovelty.UNKNOWN,
                score=max(score, 1) + (3 if linked else 0),
                supporting_only=True,
            )
        )
    return results



def _behaviour_link_candidates(
    *,
    seed_candidates: list[_Candidate],
    dependencies: list[ScopeDependencyEvidence],
    symbols: list[ScopeSymbolEvidence],
    files: list[ScopeFileEvidence],
    terms: set[str],
    base_map: dict[str, str | None],
    head_map: dict[str, str | None],
    intelligence: RepositoryIntelligence | None,
    limits: RetrievalLimits,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> list[_Candidate]:
    """Trace helpers/callers and state effects across related functions.

    Uses static text evidence only: call names in diffs/excerpts, dependency
    call edges, and named definitions in base/head snapshots. Candidates are
    relevance-ranked (calls, state links, introduced-helper ties, requirement
    terms) before budgets apply — not alphabetical file order.
    """
    changed = {item.path for item in files}
    seed_blobs = [
        candidate.excerpt
        for candidate in seed_candidates
        if candidate.kind
        in {
            EvidenceItemKind.DIFF,
            EvidenceItemKind.CHANGED_SYMBOL,
            EvidenceItemKind.HEAD_SOURCE,
            EvidenceItemKind.BASELINE_SOURCE,
            EvidenceItemKind.DEPENDENCY,
        }
    ]
    # Prefer callees referenced from PR-introduced / changed evidence.
    priority_blobs = [
        candidate.excerpt
        for candidate in seed_candidates
        if candidate.kind
        in {EvidenceItemKind.DIFF, EvidenceItemKind.CHANGED_SYMBOL}
        or candidate.novelty
        in {
            EvidenceNovelty.INTRODUCED_BY_PR,
            EvidenceNovelty.REMOVED_BY_PR,
        }
    ]
    priority_call_names = {
        name.lower() for name in _collect_call_names(priority_blobs)
    }
    introduced_helper_names = {
        (symbol.qualname or symbol.name).split(".")[-1].lower()
        for symbol in symbols
        if symbol.change_kind
        in {
            SymbolRevisionChangeKind.ADDED,
            SymbolRevisionChangeKind.MODIFIED,
        }
    }
    call_names = {name.lower() for name in _collect_call_names(seed_blobs)}
    # Expand priority callees from full head definitions of changed symbols —
    # short symbol labels / windowed diffs often omit the real call targets.
    for symbol in symbols:
        short_name = (symbol.qualname or symbol.name).split(".")[-1]
        for token in retrieval_terms(f"{symbol.name} {symbol.qualname or ''}"):
            if len(token) >= 3:
                call_names.add(token)
        call_names |= {
            name.lower() for name in _collect_call_names([symbol.explanation])
        }
        if symbol.change_kind not in {
            SymbolRevisionChangeKind.ADDED,
            SymbolRevisionChangeKind.MODIFIED,
        }:
            continue
        head_body = head_map.get(symbol.file_path)
        if not isinstance(head_body, str):
            continue
        definition = _extract_named_definition(head_body, short_name)
        if not definition:
            continue
        defined_calls = {name.lower() for name in _collect_call_names([definition])}
        priority_call_names |= defined_calls
        call_names |= defined_calls
        call_names.add(short_name.lower())
    for dep in dependencies:
        if dep.relationship_kind.value not in {
            "confirmed_call",
            "symbol_reference",
            "possible_dependency",
        }:
            continue
        call_names |= {
            name.lower()
            for name in _collect_call_names(
                [dep.explanation, *[hop.explanation or "" for hop in dep.dependency_path]]
            )
        }
    write_tokens = _collect_state_write_tokens(seed_blobs)
    read_tokens = _collect_state_read_tokens(seed_blobs)
    # Shared field vocabulary across seed evidence (bidirectional linking).
    state_tokens = write_tokens | read_tokens
    if not call_names and not state_tokens:
        return []

    search_paths = list(
        dict.fromkeys(
            [
                *[candidate.path for candidate in seed_candidates],
                *[item.path for item in files],
                *[dep.impacted_path for dep in dependencies],
                *[dep.changed_path for dep in dependencies if dep.changed_path],
            ]
        )
    )
    # Expand only to snapshot paths that actually define a linked name so
    # unchanged helpers in other modules can be traced without dumping the tree.
    for path, body in {**base_map, **head_map}.items():
        if path in search_paths:
            continue
        if classify_file_role(path) == RepositoryFileRole.TEST:
            continue
        if not isinstance(body, str) or not body.strip():
            continue
        if any(
            _extract_named_definition(body, name) for name in sorted(call_names)[:40]
        ):
            search_paths.append(path)
            continue
        # Also pull modules that write/read the same state tokens as the seed.
        if state_tokens and _source_touches_state(body, state_tokens):
            search_paths.append(path)

    # Score unique definitions first, then emit head/base payloads for the
    # highest-ranked definitions only (budget is definition-counted).
    # score, path, name, base_fn, head_fn, novelty, language, capability,
    # call_hit, reads_hit, writes_hit, priority_call, introduced_tie, term_hit,
    # protected
    ranked_defs: list[
        tuple[
            int,
            str,
            str,
            str | None,
            str | None,
            EvidenceNovelty,
            str | None,
            str | None,
            bool,
            bool,
            bool,
            bool,
            bool,
            int,
            bool,
        ]
    ] = []
    seen_defs: set[tuple[str, str]] = set()
    call_name_lower = {item.lower() for item in call_names}

    for path in search_paths:
        if classify_file_role(path) == RepositoryFileRole.TEST:
            continue
        base_body = base_map.get(path)
        head_body = head_map.get(path)
        if not isinstance(base_body, str) and not isinstance(head_body, str):
            continue
        language, capability = _language_meta(path, intelligence)
        names_in_path = set(call_names)
        # Bidirectional state linking: readers of written fields and writers of
        # fields read by newly introduced / seed helpers.
        for body in (base_body, head_body):
            if not isinstance(body, str):
                continue
            for name in _iter_definition_names(body):
                if name.lower() in call_name_lower:
                    names_in_path.add(name)
                body_fn = _extract_named_definition(body, name)
                if not body_fn or not state_tokens:
                    continue
                if _definition_reads_state(body_fn, write_tokens | state_tokens):
                    names_in_path.add(name)
                if _definition_writes_state(body_fn, read_tokens | state_tokens):
                    names_in_path.add(name)

        for name in names_in_path:
            def_key = (path, name.lower())
            if def_key in seen_defs:
                continue
            base_fn = (
                _extract_named_definition(base_body, name)
                if isinstance(base_body, str)
                else None
            )
            head_fn = (
                _extract_named_definition(head_body, name)
                if isinstance(head_body, str)
                else None
            )
            if not base_fn and not head_fn:
                continue
            sample = head_fn or base_fn or ""
            term_hit = _score_blob(f"{name} {sample}", terms)
            reads_hit = bool(
                state_tokens and _definition_reads_state(sample, state_tokens)
            )
            writes_hit = bool(
                state_tokens and _definition_writes_state(sample, state_tokens)
            )
            call_hit = name.lower() in call_name_lower
            priority_call = name.lower() in priority_call_names
            introduced_tie = _definition_tied_to_introduced_helpers(
                sample, name, introduced_helper_names
            )
            if not call_hit and not reads_hit and not writes_hit and term_hit <= 0:
                continue
            novelty = _definition_novelty(
                path=path,
                base_fn=base_fn,
                head_fn=head_fn,
                changed_paths=changed,
            )
            baseline_protected = novelty in {
                EvidenceNovelty.UNCHANGED,
                EvidenceNovelty.PRE_EXISTING,
            } and (
                priority_call
                or (call_hit and (reads_hit or writes_hit))
                or (writes_hit and term_hit > 0)
                or (reads_hit and term_hit > 0 and call_hit)
            )
            score = _behaviour_relevance_score(
                term_hit=term_hit,
                call_hit=call_hit,
                priority_call=priority_call,
                reads_hit=reads_hit,
                writes_hit=writes_hit,
                introduced_tie=introduced_tie,
                baseline_protected=baseline_protected,
            )
            # Demote incidental call-only helpers so priority callees, state-
            # linked defs, and term-relevant baseline implementations win the
            # neighbour/baseline budgets.
            if (
                call_hit
                and not priority_call
                and not introduced_tie
                and not baseline_protected
                and term_hit <= 0
                and not reads_hit
                and not writes_hit
            ):
                score = min(score, 8)
            if (
                score < 12
                and not priority_call
                and not introduced_tie
                and not baseline_protected
                and term_hit <= 0
            ):
                continue
            seen_defs.add(def_key)
            ranked_defs.append(
                (
                    score,
                    path,
                    name,
                    base_fn,
                    head_fn,
                    novelty,
                    language,
                    capability,
                    call_hit,
                    reads_hit,
                    writes_hit,
                    priority_call,
                    introduced_tie,
                    term_hit,
                    baseline_protected,
                )
            )

    ranked_defs.sort(
        key=lambda item: (-item[0], item[1], item[2].lower())
    )
    definition_budget = max(limits.max_neighbours, _DEFAULT_MAX_BEHAVIOUR_LINKS)
    results: list[_Candidate] = []
    seen_payloads: set[tuple[str, str, str, str, str]] = set()

    for (
        score,
        path,
        name,
        base_fn,
        head_fn,
        novelty,
        language,
        capability,
        call_hit,
        reads_hit,
        writes_hit,
        priority_call,
        introduced_tie,
        term_hit,
        baseline_protected,
    ) in ranked_defs[:definition_budget]:
        payloads: list[tuple[EvidenceItemKind, str, str, EvidenceNovelty, str]] = []
        if head_fn:
            head_novelty = (
                novelty
                if novelty != EvidenceNovelty.REMOVED_BY_PR
                else EvidenceNovelty.UNCHANGED
            )
            payloads.append(
                (
                    EvidenceItemKind.NEIGHBOUR_CONTEXT,
                    "head",
                    head_fn,
                    head_novelty,
                    "full",
                )
            )
            # Surface only the statements that actually changed inside a modified
            # definition so PR attribution is not whole-body.
            if (
                base_fn
                and head_novelty
                in {
                    EvidenceNovelty.PRE_EXISTING,
                    EvidenceNovelty.UNCHANGED,
                }
                and _normalize_code(base_fn) != _normalize_code(head_fn)
            ):
                changed_region = _changed_definition_region(
                    base_fn,
                    head_fn,
                    max_chars=limits.max_excerpt_chars,
                    terms=terms,
                    omission_notes=omission_notes,
                )
                if changed_region and _normalize_code(changed_region) != _normalize_code(
                    head_fn
                ):
                    # PR-introduced statements only — fulfilment-capable when cited.
                    payloads.append(
                        (
                            EvidenceItemKind.HEAD_SOURCE,
                            "head",
                            changed_region,
                            EvidenceNovelty.INTRODUCED_BY_PR,
                            "changed_region",
                        )
                    )
        if base_fn and (
            not head_fn
            or _normalize_code(base_fn) != _normalize_code(head_fn)
            or novelty
            in {
                EvidenceNovelty.UNCHANGED,
                EvidenceNovelty.PRE_EXISTING,
                EvidenceNovelty.REMOVED_BY_PR,
            }
        ):
            payloads.append(
                (
                    EvidenceItemKind.BASELINE_SOURCE
                    if novelty
                    in {
                        EvidenceNovelty.UNCHANGED,
                        EvidenceNovelty.PRE_EXISTING,
                        EvidenceNovelty.REMOVED_BY_PR,
                    }
                    else EvidenceItemKind.NEIGHBOUR_CONTEXT,
                    "base",
                    base_fn,
                    EvidenceNovelty.UNCHANGED
                    if novelty == EvidenceNovelty.UNCHANGED
                    else EvidenceNovelty.PRE_EXISTING
                    if novelty != EvidenceNovelty.REMOVED_BY_PR
                    else EvidenceNovelty.REMOVED_BY_PR,
                    "full",
                )
            )

        link_bits = []
        if call_hit:
            link_bits.append(
                "priority call target" if priority_call else "call evidence"
            )
        if reads_hit:
            link_bits.append("state read of shared field/column tokens")
        if writes_hit:
            link_bits.append("state write of shared field/column tokens")
        if introduced_tie:
            link_bits.append("tie to PR-introduced helper")
        if not link_bits and term_hit > 0:
            link_bits.append("requirement terms")

        for kind, role, excerpt, item_novelty, region_kind in payloads:
            key = (path, name, role, region_kind, item_novelty.value)
            if key in seen_payloads:
                continue
            seen_payloads.add(key)
            is_changed_region = region_kind == "changed_region"
            # Keep PR-changed statement lines intact; do not re-window away from
            # the actual base/head delta.
            if is_changed_region:
                trimmed = excerpt.strip()[: limits.max_excerpt_chars]
            else:
                trimmed = _prefer_relevant_definition_window(
                    excerpt,
                    terms,
                    limits.max_excerpt_chars,
                    omission_notes=omission_notes,
                )
            if not trimmed.strip():
                continue
            region_note = (
                " PR-introduced statements within this definition only "
                "(unchanged body statements remain baseline/supporting)."
                if is_changed_region
                else ""
            )
            if is_changed_region:
                explanation = (
                    f"PR-introduced region of definition '{name}' connected via "
                    f"{' and '.join(dict.fromkeys(link_bits)) or 'related evidence'} "
                    f"(relevance_score={score}). "
                    f"Novelty versus base: {item_novelty.value}.{region_note}"
                )
                selection_reason = EvidenceSelectionReason.HEAD_IMPLEMENTATION
                supporting_only = False
            else:
                explanation = (
                    f"Behaviour-link: definition '{name}' connected via "
                    f"{' and '.join(dict.fromkeys(link_bits)) or 'related evidence'} "
                    f"(relevance_score={score}). "
                    f"Novelty versus base: {item_novelty.value}. Supporting "
                    "context for cross-function reasoning — not PR fulfilment proof "
                    "by itself."
                )
                selection_reason = (
                    EvidenceSelectionReason.BASELINE_IMPLEMENTATION
                    if role == "base"
                    else EvidenceSelectionReason.NEIGHBOUR_CONTEXT
                )
                supporting_only = True
            # Protect decisive baseline callees/state transitions under budgets;
            # PR changed-regions stay fulfilment-capable but are not "baseline protect".
            item_protected = (bool(baseline_protected) and not is_changed_region) or (
                path in changed and name.lower() in priority_call_names
            )
            results.append(
                _Candidate(
                    kind=kind,
                    path=path,
                    revision_role=role,
                    excerpt=trimmed,
                    selection_reason=selection_reason,
                    selection_explanation=explanation,
                    novelty=item_novelty,
                    score=score,
                    supporting_only=supporting_only,
                    symbol_name=name,
                    language=language,
                    language_capability=capability,
                    protected=item_protected,
                )
            )
    return results



def _definition_tied_to_introduced_helpers(
    definition: str,
    name: str,
    introduced_helper_names: set[str],
) -> bool:
    """True when the definition calls or is an introduced helper name."""
    if not introduced_helper_names:
        return False
    if name.lower() in introduced_helper_names:
        return True
    called = {item.lower() for item in _collect_call_names([definition])}
    return bool(called & introduced_helper_names)



def _collect_call_names(blobs: list[str]) -> set[str]:
    names: set[str] = set()
    for blob in blobs:
        cleaned = "\n".join(
            line[1:] if line.startswith(("+", "-")) and not line.startswith(("+++", "---")) else line
            for line in blob.splitlines()
        )
        for match in _CALL_NAME_RE.finditer(cleaned):
            name = match.group(1)
            if name not in _CALL_NOISE and not name[0].isupper():
                names.add(name)
        for match in _ATTR_CALL_RE.finditer(cleaned):
            name = match.group(1)
            if name not in _CALL_NOISE:
                names.add(name)
    return names



def _collect_state_write_tokens(blobs: list[str]) -> set[str]:
    """Collect attribute / mapping / SQL column write tokens from seed evidence."""
    tokens: set[str] = set()
    for blob in blobs:
        text = "\n".join(_iter_code_lines(blob, prefer_added=True))
        for match in _STATE_WRITE_RE.finditer(text):
            tokens.add(match.group(1).lower())
        for match in _MAPPING_WRITE_RE.finditer(text):
            tokens.add(match.group(1).lower())
        for match in _SQL_SET_RE.finditer(text):
            tokens.add(match.group(1).lower())
            # Capture additional columns in the same SET clause.
            set_span = text[match.start() : match.start() + 240]
            for item in _SQL_SET_ITEM_RE.finditer(set_span):
                tokens.add(item.group(1).lower())
    return {token for token in tokens if _is_usable_state_token(token)}



def _collect_state_read_tokens(blobs: list[str]) -> set[str]:
    """Collect attribute / mapping / SQL column read tokens from seed evidence."""
    tokens: set[str] = set()
    for blob in blobs:
        text = "\n".join(_iter_code_lines(blob))
        for match in _STATE_READ_RE.finditer(text):
            tokens.add(match.group(1).lower())
        for match in _MAPPING_READ_RE.finditer(text):
            tokens.add(match.group(1).lower())
        for match in _SQL_WHERE_EQ_RE.finditer(text):
            tokens.add(match.group(1).lower())
        # SQL SELECT ... WHERE col = 'value' already covered; also bare
        # "status = 'active'" fragments inside concatenated SQL strings.
        for match in re.finditer(
            r"""(?i)\b([A-Za-z_][A-Za-z0-9_]{1,})\s*=\s*['\"][^'\"]+['\"]""",
            text,
        ):
            tokens.add(match.group(1).lower())
    return {token for token in tokens if _is_usable_state_token(token)}



def _definition_state_tokens(definition: str) -> tuple[set[str], set[str]]:
    writes = _collect_state_write_tokens([definition])
    reads = _collect_state_read_tokens([definition])
    return writes, reads



def _definition_reads_state(definition: str, state_tokens: set[str]) -> bool:
    if not state_tokens:
        return False
    _writes, reads = _definition_state_tokens(definition)
    return bool(reads & state_tokens)



def _definition_writes_state(definition: str, state_tokens: set[str]) -> bool:
    if not state_tokens:
        return False
    writes, _reads = _definition_state_tokens(definition)
    return bool(writes & state_tokens)



def _source_touches_state(source: str, state_tokens: set[str]) -> bool:
    if not state_tokens:
        return False
    writes, reads = _definition_state_tokens(source)
    return bool((writes | reads) & state_tokens)



def _test_candidates(
    *,
    base_map: dict[str, str | None],
    head_map: dict[str, str | None],
    files: list[ScopeFileEvidence],
    terms: set[str],
    intelligence: RepositoryIntelligence | None,
    limits: RetrievalLimits,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> list[_Candidate]:
    results: list[_Candidate] = []
    test_paths = {
        path
        for path in set(base_map) | set(head_map) | {item.path for item in files}
        if classify_file_role(path) == RepositoryFileRole.TEST
    }
    for path in sorted(test_paths):
        language, capability = _language_meta(path, intelligence)
        # Prefer head, then diff excerpt, then base.
        body = head_map.get(path) or base_map.get(path)
        file_diff = next((item for item in files if item.path == path), None)
        if not body and file_diff and file_diff.diff_excerpt:
            body = file_diff.diff_excerpt
        if not isinstance(body, str) or not body.strip():
            continue
        score = _score_blob(f"{path}\n{body}", terms)
        if score <= 0:
            continue
        discovered = extract_assertions(body, limit=limits.max_assertions * 2)
        associated = relevant_assertions(
            discovered, terms, limit=limits.max_assertions
        )
        if associated:
            reason = EvidenceSelectionReason.TEST_ASSERTION
            explanation = (
                "Test source matched requirement terms and contains assertion "
                "statements associated with this acceptance criterion "
                "(filenames and test function names alone are not proof)."
            )
            excerpt_source = "\n".join(associated[: limits.max_assertions])
            body_excerpt = _relevant_excerpt(
                body,
                terms,
                limits.max_excerpt_chars // 2,
                omission_notes=omission_notes,
            )
            excerpt = excerpt_source
            if body_excerpt:
                excerpt = f"{excerpt_source}\n\n{body_excerpt}"[: limits.max_excerpt_chars]
            assertions = associated
            supporting_only = False
            score_boost = 15
        elif discovered:
            # Assertions exist in the file but do not share vocabulary with this AC.
            reason = EvidenceSelectionReason.TEST_PATH_MATCH
            explanation = (
                "Test path/source matched requirement terms and assertions were "
                "found, but none were associated with this acceptance criterion; "
                "unrelated assertions are not treated as behavioural proof."
            )
            excerpt = _relevant_excerpt(
                body,
                terms,
                limits.max_excerpt_chars,
                omission_notes=omission_notes,
            )
            if not excerpt:
                continue
            assertions = []
            supporting_only = True
            score_boost = 2
        else:
            reason = EvidenceSelectionReason.TEST_PATH_MATCH
            explanation = (
                "Test path/source matched requirement terms but no assertion "
                "statements were extracted; not treated as behavioural proof. "
                "Assertion extraction may be incomplete for this test style."
            )
            excerpt = _relevant_excerpt(
                body,
                terms,
                limits.max_excerpt_chars,
                omission_notes=omission_notes,
            )
            if not excerpt:
                continue
            assertions = []
            supporting_only = True
            score_boost = 2
        novelty = _head_novelty(
            path,
            base_map.get(path),
            head_map.get(path),
            {item.path for item in files},
        )
        results.append(
            _Candidate(
                kind=EvidenceItemKind.TEST,
                path=path,
                revision_role="head" if head_map.get(path) else "diff",
                excerpt=excerpt,
                selection_reason=reason,
                selection_explanation=explanation,
                novelty=novelty,
                score=score + score_boost,
                supporting_only=supporting_only,
                assertions=assertions,
                language=language,
                language_capability=capability,
            )
        )
    return results



def _candidate_paths(
    files: list[ScopeFileEvidence],
    symbols: list[ScopeSymbolEvidence],
    dependencies: list[ScopeDependencyEvidence],
    terms: set[str],
    *,
    base_map: dict[str, str | None] | None = None,
    head_map: dict[str, str | None] | None = None,
) -> list[str]:
    paths: list[str] = []
    for item in files:
        if _score_blob(f"{item.path}\n{item.diff_excerpt or ''}", terms) > 0 or not terms:
            paths.append(item.path)
    for symbol in symbols:
        if _score_blob(f"{symbol.name} {symbol.file_path}", terms) > 0 or not terms:
            paths.append(symbol.file_path)
    for dep in dependencies:
        blob = f"{dep.impacted_path} {dep.changed_path or ''} {dep.explanation}"
        if _score_blob(blob, terms) > 0:
            paths.append(dep.impacted_path)
            if dep.changed_path:
                paths.append(dep.changed_path)
    # Also consider unchanged snapshot files that match the requirement terms so
    # pre-existing behaviour can be distinguished from PR-introduced changes.
    for path, body in {**(base_map or {}), **(head_map or {})}.items():
        if classify_file_role(path) == RepositoryFileRole.TEST:
            continue
        if isinstance(body, str) and _score_blob(f"{path}\n{body}", terms) > 0:
            paths.append(path)
    return list(dict.fromkeys(paths))



def _candidate_is_decisive(candidate: _Candidate) -> bool:
    if candidate.supporting_only:
        return False
    if candidate.protected:
        return True
    if candidate.kind in {
        EvidenceItemKind.DIFF,
        EvidenceItemKind.CHANGED_SYMBOL,
        EvidenceItemKind.BASELINE_SOURCE,
        EvidenceItemKind.HEAD_SOURCE,
    }:
        return True
    if candidate.kind == EvidenceItemKind.NEIGHBOUR_CONTEXT and candidate.novelty in {
        EvidenceNovelty.PRE_EXISTING,
        EvidenceNovelty.UNCHANGED,
    }:
        return True
    return False



def _apply_budgets(
    ranked: list[_Candidate],
    limits: RetrievalLimits,
    *,
    path_ledger: _ChangedPathLedger | None = None,
) -> tuple[list[_Candidate], list[str], list[str], bool]:
    caps = {
        EvidenceItemKind.DIFF: limits.max_diffs,
        EvidenceItemKind.BASELINE_SOURCE: limits.max_baseline,
        EvidenceItemKind.HEAD_SOURCE: limits.max_head,
        EvidenceItemKind.CHANGED_SYMBOL: limits.max_symbols,
        EvidenceItemKind.DEPENDENCY: limits.max_dependencies,
        EvidenceItemKind.TEST: limits.max_tests,
        EvidenceItemKind.NEIGHBOUR_CONTEXT: limits.max_neighbours,
    }
    counts = {kind: 0 for kind in caps}
    selected: list[_Candidate] = []
    kind_omitted: list[str] = []
    char_omitted: list[str] = []
    decisive_omitted = False
    used_chars = 0

    def _ledger_budget_outcome(candidate: _Candidate, *, selected_flag: bool) -> None:
        if path_ledger is None or candidate.path not in path_ledger:
            return
        # C5.3.2.3: selection bookkeeping is DIFF-inspection state only — a
        # head/symbol/neighbour candidate on the same path must not imply the
        # changed-file diff was inspected or retained.
        if candidate.kind != EvidenceItemKind.DIFF:
            return
        if selected_flag:
            path_ledger.record(candidate.path, _PATH_OUTCOME_SELECTED)
        else:
            path_ledger.record(candidate.path, _PATH_OUTCOME_BUDGET_OMITTED)

    def _try_select(candidate: _Candidate) -> bool:
        nonlocal used_chars, decisive_omitted
        if not candidate.protected and counts[candidate.kind] >= caps[candidate.kind]:
            kind_omitted.append(
                f"type={candidate.kind.value}; path={candidate.path}; "
                f"symbol={candidate.symbol_name or '-'}; "
                f"omission=kind_budget (limit={caps[candidate.kind]})"
            )
            if _candidate_is_decisive(candidate):
                decisive_omitted = True
            _ledger_budget_outcome(candidate, selected_flag=False)
            return False
        size = len(candidate.excerpt)
        if (
            selected
            and used_chars + size > limits.max_package_chars
            and not candidate.protected
        ):
            char_omitted.append(
                f"type={candidate.kind.value}; path={candidate.path}; "
                f"symbol={candidate.symbol_name or '-'}; "
                f"omission=package_char_budget (limit={limits.max_package_chars})"
            )
            if _candidate_is_decisive(candidate):
                decisive_omitted = True
            _ledger_budget_outcome(candidate, selected_flag=False)
            return False
        selected.append(candidate)
        counts[candidate.kind] += 1
        used_chars += size
        _ledger_budget_outcome(candidate, selected_flag=True)
        return True

    # Pass 1: reserve the inspected PR diff, then protected baseline/callee
    # evidence. A decisive changed-file diff must not lose the package budget
    # to neighbour excerpts; the judge needs the PR change itself.
    for candidate in ranked:
        if (
            candidate.kind == EvidenceItemKind.DIFF
            and not candidate.supporting_only
        ):
            _try_select(candidate)
    # Decisive changed content: the full changed function and same-file
    # callees must stay in the package even when the char budget is tight.
    for candidate in ranked:
        if candidate.kind == EvidenceItemKind.CHANGED_SYMBOL:
            _try_select(candidate)
    for candidate in ranked:
        if candidate.protected:
            _try_select(candidate)
    selected_ids = {id(item) for item in selected}
    # Pass 2: remaining ranked candidates fill leftover budget.
    for candidate in ranked:
        if id(candidate) in selected_ids:
            continue
        _try_select(candidate)
    return selected, kind_omitted, char_omitted, decisive_omitted



def _to_item(
    index: int,
    candidate: _Candidate,
    *,
    limits: RetrievalLimits,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> RetrievedEvidenceItem:
    start_line, end_line = _line_range(candidate.excerpt, candidate.start_line)
    raw_excerpt = candidate.excerpt or ""
    excerpt_limit = limits.max_excerpt_chars
    if candidate.protected or candidate.kind in {
        EvidenceItemKind.DIFF,
        EvidenceItemKind.CHANGED_SYMBOL,
    }:
        # Changed hunks and full changed-function bodies are decisive and are
        # not clipped to the neighbour excerpt cap.
        excerpt_limit = max(excerpt_limit, len(raw_excerpt))
    elif (
        omission_notes is not None
        and len(raw_excerpt) > limits.max_excerpt_chars
    ):
        omission_notes.to_item_clips += 1
    return RetrievedEvidenceItem(
        evidence_id=f"reqev-{index:03d}",
        kind=candidate.kind,
        path=candidate.path,
        revision_role=candidate.revision_role,  # type: ignore[arg-type]
        excerpt=raw_excerpt[:excerpt_limit],
        start_line=start_line,
        end_line=end_line,
        symbol_name=candidate.symbol_name,
        symbol_stable_key=candidate.symbol_stable_key,
        selection_reason=candidate.selection_reason,
        selection_explanation=candidate.selection_explanation,
        novelty=candidate.novelty,
        language=candidate.language,
        language_capability=candidate.language_capability,
        supporting_only=candidate.supporting_only,
        assertions=list(candidate.assertions),
        relevance_score=candidate.score,
    )



def _symbol_novelty(change_kind: SymbolRevisionChangeKind) -> EvidenceNovelty:
    """Map symbol revision change_kind to EvidenceNovelty (C1 contract).

    Added → introduced_by_pr; deleted → removed_by_pr. Modified means the
    symbol identity changed across revisions — not that requirement-relevant
    statements are newly introduced (aligns with ``_definition_novelty``).
    PR-introduced proof for modified symbols remains diffs / changed-region
    excerpts.
    """
    if change_kind == SymbolRevisionChangeKind.ADDED:
        return EvidenceNovelty.INTRODUCED_BY_PR
    if change_kind == SymbolRevisionChangeKind.DELETED:
        return EvidenceNovelty.REMOVED_BY_PR
    if change_kind == SymbolRevisionChangeKind.MODIFIED:
        return EvidenceNovelty.PRE_EXISTING
    return EvidenceNovelty.UNKNOWN



def _head_novelty(
    path: str,
    base_body: str | None,
    head_body: str | None,
    changed_paths: set[str],
) -> EvidenceNovelty:
    """File-level novelty from base/head bodies (C1 contract).

    Missing base → ``unknown`` (never assumed pre_existing). Modified files
    with a usable base stay ``pre_existing``; new files (empty/missing base
    content with head) are ``introduced_by_pr``. PR-introduced statements in
    modified files come from diffs / changed-region excerpts, not whole-file
    head labels.
    """
    if path in changed_paths:
        if base_body is None:
            return EvidenceNovelty.UNKNOWN
        if not (base_body or "").strip() and head_body:
            # New file at head — the whole head body is PR-introduced.
            return EvidenceNovelty.INTRODUCED_BY_PR
        # Modified existing file: head snapshots mix unchanged baseline lines with
        # PR edits. Pre-existing behaviour must not be treated as newly fulfilled;
        # PR-introduced proof comes from diffs, not whole-file head excerpts.
        return EvidenceNovelty.PRE_EXISTING
    if base_body is not None and head_body is not None and base_body == head_body:
        return EvidenceNovelty.UNCHANGED
    if base_body is not None and head_body is not None:
        return EvidenceNovelty.PRE_EXISTING
    if base_body is None:
        return EvidenceNovelty.UNKNOWN
    # Base-only retained snapshot outside the changed-path set.
    return EvidenceNovelty.PRE_EXISTING



def _language_meta(
    path: str, intelligence: RepositoryIntelligence | None
) -> tuple[str | None, str | None]:
    language = detect_language_for_path(path)
    if language is None:
        return None, None
    if intelligence and language in intelligence.capability_summary:
        return language, intelligence.capability_summary[language]
    return language, language_capability(language).value



def _capability_limitations(
    intelligence: RepositoryIntelligence | None,
    files: list[ScopeFileEvidence],
    head_map: dict[str, str | None],
    base_map: dict[str, str | None],
) -> list[str]:
    notes: list[str] = []
    if intelligence is None:
        return notes
    touched = {item.path for item in files} | set(head_map) | set(base_map)
    languages = {
        detect_language_for_path(path)
        for path in touched
        if detect_language_for_path(path)
    }
    for language in sorted(lang for lang in languages if lang):
        capability = intelligence.capability_summary.get(
            language, language_capability(language).value
        )
        if capability == LanguageAnalysisCapability.DIFF_TEXT_ONLY.value:
            notes.append(
                f"Language '{language}' is diff_text_only; retrieval uses textual "
                "diffs/snapshots without AST/import structure."
            )
        elif capability == LanguageAnalysisCapability.UNSUPPORTED.value:
            notes.append(
                f"Language '{language}' is unsupported for structural analysis; "
                "retrieved excerpts are best-effort text only."
            )
    return list(dict.fromkeys(notes))



def _diff_richness(item: RetrievedEvidenceItem) -> tuple[int, int, int]:
    """Prefer diffs that expose more PR-introduced implementation lines."""
    excerpt = item.excerpt or ""
    added = sum(
        1
        for line in excerpt.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    guards = len(
        re.findall(r"\braise\b|\bthrow\b|[<>]=?|==|\bif\b", excerpt, flags=re.I)
    )
    return (added, guards, len(excerpt))



def _share_cross_requirement_evidence(
    packages: list[RequirementEvidencePackage],
    *,
    limits: RetrievalLimits,
) -> list[RequirementEvidencePackage]:
    """Propagate shared PR diffs / introduced symbols across related AC packages."""
    if len(packages) < 2:
        return packages

    best_diff_by_path: dict[str, RetrievedEvidenceItem] = {}
    symbols_by_path: dict[str, dict[str, RetrievedEvidenceItem]] = {}
    behaviour_links: dict[tuple[str, str, str], RetrievedEvidenceItem] = {}
    for package in packages:
        for item in package.items:
            if (
                item.kind == EvidenceItemKind.DIFF
                and item.novelty == EvidenceNovelty.INTRODUCED_BY_PR
                and not item.supporting_only
            ):
                current = best_diff_by_path.get(item.path)
                if current is None or _diff_richness(item) > _diff_richness(current):
                    best_diff_by_path[item.path] = item
            if (
                item.kind == EvidenceItemKind.CHANGED_SYMBOL
                and item.novelty
                in {
                    EvidenceNovelty.INTRODUCED_BY_PR,
                    EvidenceNovelty.REMOVED_BY_PR,
                }
            ):
                key = item.symbol_stable_key or item.symbol_name or item.excerpt
                symbols_by_path.setdefault(item.path, {})[key] = item
            if item.kind in {
                EvidenceItemKind.NEIGHBOUR_CONTEXT,
                EvidenceItemKind.BASELINE_SOURCE,
            } and item.symbol_name:
                link_key = (item.path, item.symbol_name, item.revision_role)
                current_link = behaviour_links.get(link_key)
                if current_link is None or len(item.excerpt) > len(current_link.excerpt):
                    behaviour_links[link_key] = item

    if not best_diff_by_path and not symbols_by_path and not behaviour_links:
        return packages

    # Requirements that share substantive statement terms are related: the same
    # PR-introduced behaviour evidence should be available to each of them.
    statement_terms = {
        package.requirement_id: retrieval_terms(package.statement)
        for package in packages
    }
    related_ids: dict[str, set[str]] = {
        package.requirement_id: set() for package in packages
    }
    package_ids = [package.requirement_id for package in packages]
    for index, left_id in enumerate(package_ids):
        left_terms = statement_terms.get(left_id) or set()
        for right_id in package_ids[index + 1 :]:
            right_terms = statement_terms.get(right_id) or set()
            if len(left_terms & right_terms) >= 2:
                related_ids[left_id].add(right_id)
                related_ids[right_id].add(left_id)

    paths_by_requirement: dict[str, set[str]] = {}
    for package in packages:
        paths_by_requirement[package.requirement_id] = {
            item.path
            for item in package.items
            if item.kind
            in {
                EvidenceItemKind.DIFF,
                EvidenceItemKind.HEAD_SOURCE,
                EvidenceItemKind.CHANGED_SYMBOL,
            }
        }

    shared: list[RequirementEvidencePackage] = []
    for package in packages:
        terms = retrieval_terms(package.statement)
        pkg_paths = {item.path for item in package.items}
        related_paths = set(pkg_paths)
        for peer_id in related_ids.get(package.requirement_id, set()):
            related_paths |= paths_by_requirement.get(peer_id, set())
        for path, diff_item in best_diff_by_path.items():
            if path in related_paths or _score_blob(diff_item.excerpt, terms) > 0:
                related_paths.add(path)
            elif _score_blob(path, terms) > 0:
                related_paths.add(path)

        merged_items = list(package.items)
        existing_diff_paths = {
            item.path
            for item in merged_items
            if item.kind == EvidenceItemKind.DIFF and not item.supporting_only
        }
        existing_symbol_keys = {
            (item.path, item.symbol_stable_key or item.symbol_name or item.excerpt)
            for item in merged_items
            if item.kind == EvidenceItemKind.CHANGED_SYMBOL
        }
        injected = 0

        for path in sorted(related_paths):
            best = best_diff_by_path.get(path)
            if best is not None:
                replaced = False
                for index, item in enumerate(merged_items):
                    if (
                        item.kind == EvidenceItemKind.DIFF
                        and item.path == path
                        and not item.supporting_only
                    ):
                        if _diff_richness(best) > _diff_richness(item):
                            merged_items[index] = best.model_copy(
                                update={
                                    "evidence_id": item.evidence_id,
                                    "selection_explanation": (
                                        item.selection_explanation
                                        + " Shared richer PR-introduced diff evidence "
                                        "from related acceptance-criterion packages."
                                    ),
                                }
                            )
                            injected += 1
                        replaced = True
                        break
                if not replaced and path not in existing_diff_paths:
                    merged_items.append(
                        best.model_copy(
                            update={
                                "selection_explanation": (
                                    best.selection_explanation
                                    + " Shared from related acceptance-criterion "
                                    "packages for cross-requirement consistency."
                                ),
                            }
                        )
                    )
                    existing_diff_paths.add(path)
                    injected += 1

            for key, symbol in symbols_by_path.get(path, {}).items():
                symbol_key = (path, key)
                if symbol_key in existing_symbol_keys:
                    continue
                if (
                    path not in pkg_paths
                    and _score_blob(
                        f"{symbol.symbol_name or ''} {symbol.excerpt}", terms
                    )
                    <= 0
                    and path not in related_paths
                ):
                    continue
                merged_items.append(
                    symbol.model_copy(
                        update={
                            "selection_explanation": (
                                symbol.selection_explanation
                                + " Shared introduced symbol evidence for helper/"
                                "caller reasoning across related criteria."
                            ),
                        }
                    )
                )
                existing_symbol_keys.add(symbol_key)
                injected += 1

        existing_link_keys = {
            (item.path, item.symbol_name or "", item.revision_role)
            for item in merged_items
            if item.kind
            in {
                EvidenceItemKind.NEIGHBOUR_CONTEXT,
                EvidenceItemKind.BASELINE_SOURCE,
            }
            and item.symbol_name
        }
        for link_key, link_item in behaviour_links.items():
            link_path, _symbol_name, _role = link_key
            if link_path not in related_paths and link_path not in pkg_paths:
                if _score_blob(f"{link_item.symbol_name or ''} {link_item.excerpt}", terms) <= 0:
                    continue
            if link_key in existing_link_keys:
                continue
            merged_items.append(
                link_item.model_copy(
                    update={
                        "selection_explanation": (
                            link_item.selection_explanation
                            + " Shared cross-function behaviour link across related "
                            "acceptance-criterion packages."
                        ),
                    }
                )
            )
            existing_link_keys.add(link_key)
            injected += 1

        if not injected:
            shared.append(package)
            continue

        own_keys = {
            _evidence_identity(item) for item in package.items
        }
        own_items = [
            item for item in merged_items if _evidence_identity(item) in own_keys
        ]
        injected_items = [
            item for item in merged_items if _evidence_identity(item) not in own_keys
        ]

        def _share_priority(item: RetrievedEvidenceItem) -> tuple[int, int]:
            if item.kind == EvidenceItemKind.DIFF and not item.supporting_only:
                return (0, -len(item.excerpt or ""))
            if item.kind == EvidenceItemKind.CHANGED_SYMBOL:
                return (1, -len(item.excerpt or ""))
            if item.kind == EvidenceItemKind.HEAD_SOURCE and not item.supporting_only:
                return (2, -len(item.excerpt or ""))
            if item.kind == EvidenceItemKind.BASELINE_SOURCE or (
                item.kind == EvidenceItemKind.NEIGHBOUR_CONTEXT
                and item.novelty
                in {
                    EvidenceNovelty.PRE_EXISTING,
                    EvidenceNovelty.UNCHANGED,
                }
            ):
                return (3, -len(item.excerpt or ""))
            if item.kind in {
                EvidenceItemKind.NEIGHBOUR_CONTEXT,
                EvidenceItemKind.BASELINE_SOURCE,
            }:
                return (4, -len(item.excerpt or ""))
            return (5, -len(item.excerpt or ""))

        def _is_decisive(item: RetrievedEvidenceItem) -> bool:
            if (
                item.kind == EvidenceItemKind.HEAD_SOURCE
                and "same-file function called by a changed function"
                in (item.selection_explanation or "")
            ):
                return True
            if item.supporting_only:
                return False
            if item.kind == EvidenceItemKind.DIFF and not item.supporting_only:
                return True
            if item.kind == EvidenceItemKind.HEAD_SOURCE and not item.supporting_only:
                return True
            if item.kind == EvidenceItemKind.CHANGED_SYMBOL:
                return True
            if item.kind == EvidenceItemKind.BASELINE_SOURCE:
                return True
            if item.kind == EvidenceItemKind.NEIGHBOUR_CONTEXT and item.novelty in {
                EvidenceNovelty.PRE_EXISTING,
                EvidenceNovelty.UNCHANGED,
            }:
                return True
            return False

        # Protect this requirement's own evidence before accepting shared extras.
        own_decisive = sorted(
            [item for item in own_items if _is_decisive(item)],
            key=_share_priority,
        )
        own_supporting = sorted(
            [item for item in own_items if not _is_decisive(item)],
            key=_share_priority,
        )
        injected_decisive = sorted(
            [item for item in injected_items if _is_decisive(item)],
            key=_share_priority,
        )
        injected_supporting = sorted(
            [item for item in injected_items if not _is_decisive(item)],
            key=_share_priority,
        )

        renumbered: list[RetrievedEvidenceItem] = []
        dropped: list[RetrievedEvidenceItem] = []
        dropped_own_decisive: list[RetrievedEvidenceItem] = []
        used_chars = 0

        def _try_keep(
            item: RetrievedEvidenceItem, *, protect: bool
        ) -> None:
            nonlocal used_chars
            size = len(item.excerpt or "")
            if (
                renumbered
                and used_chars + size > limits.max_package_chars
                and not protect
            ):
                dropped.append(item)
                return
            renumbered.append(item)
            used_chars += size

        # Pass 1: always reserve capacity for this requirement's own decisive items.
        for item in own_decisive:
            _try_keep(item, protect=True)
        # Pass 2: shared decisive extras fill leftover budget only.
        for item in injected_decisive:
            _try_keep(item, protect=False)
        # Pass 3: own supporting, then shared supporting.
        for item in own_supporting:
            _try_keep(item, protect=False)
        for item in injected_supporting:
            _try_keep(item, protect=False)

        omitted = list(package.omitted_evidence)
        for item in dropped:
            label = item.symbol_name or item.path
            own = _evidence_identity(item) in own_keys
            omitted.append(
                f"requirement={package.requirement_id}; type={item.kind.value}; "
                f"path={item.path}; symbol={item.symbol_name or '-'}; "
                f"omission=cross_requirement_char_budget "
                f"(limit={limits.max_package_chars}; "
                f"owned={'yes' if own else 'shared'}; "
                f"label={label})"
            )
        renumbered = [
            item.model_copy(update={"evidence_id": f"reqev-{index:03d}"})
            for index, item in enumerate(renumbered, start=1)
        ]

        direct = sum(1 for item in renumbered if not item.supporting_only)
        supporting = sum(1 for item in renumbered if item.supporting_only)
        limitations = list(package.limitations)
        limitations.append(
            "Fulfilment-capable PR diffs and introduced symbols were shared "
            "across related acceptance-criterion packages that touch the same "
            "changed paths so helper/caller behaviour is assessed consistently. "
            "Each requirement's own decisive evidence is preserved before shared "
            "extras consume remaining package budget."
        )
        if dropped_own_decisive:
            limitations.append(
                f"{len(dropped_own_decisive)} owned decisive evidence item(s) for "
                f"{package.requirement_id} could not fit the package character "
                "budget even before shared extras; retrieval is incomplete for "
                "this requirement."
            )
        elif dropped:
            shared_decisive_drops = [
                item for item in dropped if _is_decisive(item)
            ]
            if shared_decisive_drops:
                limitations.append(
                    f"{len(shared_decisive_drops)} shared decisive evidence "
                    f"item(s) were omitted for {package.requirement_id} after "
                    "preserving owned decisive evidence; owned retrieval remains "
                    "complete when no owned decisive items were dropped."
                )
            else:
                limitations.append(
                    f"{len(dropped)} non-decisive supporting item(s) were omitted "
                    f"for {package.requirement_id} after cross-requirement sharing "
                    "reached the package character budget."
                )
        explanation = package.explanation
        if injected:
            explanation += (
                f" Shared {injected} cross-requirement evidence item(s) for "
                "consistent acceptance-criterion assessment."
            )
        # Completeness can only stay false or become false — sharing never
        # restores a flag that packaging already fail-closed (C5.1 / C5.3.1).
        retrieval_complete = package.retrieval_complete and not dropped_own_decisive
        baseline_complete = package.baseline_complete
        updated = package.model_copy(
            update={
                "items": renumbered,
                "omitted_evidence": list(dict.fromkeys(omitted)),
                "retrieval_complete": retrieval_complete,
                "baseline_complete": baseline_complete,
                "changed_content_complete": (
                    False
                    if dropped_own_decisive
                    else package.changed_content_complete
                ),
                "direct_evidence_count": direct,
                "supporting_evidence_count": supporting,
                "limitations": list(dict.fromkeys(limitations)),
                "explanation": explanation,
            }
        )
        shared.append(
            updated.model_copy(
                update={
                    "behavioural_covering_found": bool(
                        _package_baseline_establishes_behaviour(
                            updated, updated.statement
                        )
                    )
                }
            )
        )
    return shared



def _evidence_identity(item: RetrievedEvidenceItem) -> tuple[Any, ...]:
    """Stable identity for protecting owned package items during sharing."""
    return (
        item.kind.value,
        item.path,
        item.revision_role,
        item.symbol_stable_key or item.symbol_name or "",
        item.novelty.value if item.novelty is not None else "",
        (item.excerpt or "")[:120],
    )

