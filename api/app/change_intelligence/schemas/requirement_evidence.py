"""Phase 8.2 Phase-2 — requirement-driven evidence retrieval contracts.

Evidence packages only. Does not encode fulfilment judgments or change
Phase 8.2 classification rules.

=============================================================================
Evidence novelty contract (Phase C1 — frozen)
=============================================================================

Canonical field
---------------
``RetrievedEvidenceItem.novelty`` (``EvidenceNovelty``) is the sole stored
novelty classification for Scope Validation. Phase-2 packaging / windowing
writers assign it; assessment gate, resolution, recovery, LLM prompts, and
dashboard mapping **consume** it. They must not invent a parallel novelty enum
or silently remap values.

Propagation (Phase C3)
----------------------
Package item → ``_canonical_package_novelty`` / ``_package_catalogue`` →
LLM ``_package_prompt``, gate, resolution, recovery → dashboard evidence rows.
Legacy spine ``_evidence_catalogue`` is novelty-blind (``novelty: null``) and
must not invent labels.

Consumer eligibility (Phase C4.1)
---------------------------------
Preexisting evidence for gate / resolution / recovery requires confirmed
``pre_existing`` or ``unchanged`` novelty (or explicit ``supporting_only`` for
supporting-side citations). ``unknown`` never counts as preexisting or as
fulfilment-capable. Fulfilment-capable requires ``introduced_by_pr`` plus kind
and assertion rules — kind alone never overrides novelty.

Behavioural-delta baseline (Phase C4.2)
---------------------------------------
PR-vs-baseline comparison uses confirmed preexisting excerpts (and cited
``supporting_only``). Missing/incomplete baseline metadata with an empty
confirmed baseline partition must not prove behavioural novelty by subtracting
against nothing. Prefer ``baseline_complete`` (C5.1) over overloading
``retrieval_complete`` for that judgment.

``fulfilment_capable`` (catalogue bool from ``_item_fulfilment_capable``) is a
**derived capability**: whether an item may independently support
PR-fulfilment claims. It is not a novelty class and must not be treated as one.

Enum meanings (relative to the PR base revision)
------------------------------------------------
- ``introduced_by_pr`` — The excerpt is PR-introduced behaviour (new file,
  added definition, or a changed-region / diff hunk that surfaces statements
  not present unchanged at base).
- ``pre_existing`` — The excerpt reflects behaviour that already existed at
  base (including head/definition bodies of **modified** files/defs that still
  contain baseline statements). PR-introduced proof must come from diffs or
  changed-region excerpts, not from labeling the whole modified body as new.
- ``unchanged`` — Base and head comparison shows the same content for the
  scoped unit (file or definition).
- ``removed_by_pr`` — Present at base, absent at head on a changed path.
- ``unknown`` — Novelty cannot be confirmed (missing baseline, incomplete
  comparison, or insufficient revision context). **Unknown is not
  pre-existing** and must not be used as proof that behaviour existed before
  the PR, nor as proof it was introduced by the PR.

Baseline / head comparison rules
--------------------------------
- Both sides present and equal (normalized) → ``unchanged``.
- Both sides present and differ for a **definition or whole-file head
  snapshot** → ``pre_existing`` (modified ≠ newly introduced behaviour).
- Head only, path in changed set → ``introduced_by_pr``; otherwise ``unknown``.
- Base only, path in changed set → ``removed_by_pr``; otherwise often
  ``pre_existing`` for retained baseline snapshots.
- Missing base snapshot / no comparable peer → prefer ``unknown`` (or package
  limitations stating novelty cannot be confirmed). Do not upgrade ``unknown``
  to ``pre_existing`` without base evidence.

Distinctions (mandatory)
------------------------
- **Modified file ≠ newly introduced behaviour.** A path in the PR diff set
  may still carry mostly baseline statements; head snapshots of modified files
  are ``pre_existing`` unless the excerpt is a new file or an explicitly
  extracted changed region labeled ``introduced_by_pr``.
- **Modified symbol ≠ newly introduced behaviour.** Graph/symbol ``MODIFIED``
  means the symbol identity changed across revisions; it does not by itself
  prove requirement-relevant statements are new. Writers label modified
  symbols ``pre_existing``; PR-introduced proof remains diffs / changed-region
  excerpts.
- **Changed diff hunk ≠ fulfilment proof.** Diff items are typically
  ``introduced_by_pr`` and may be fulfilment-capable by kind, but gate /
  resolution still require requirement-relevant grounding; novelty alone does
  not award ``implements`` / ``modified``.
- **Unknown ≠ pre-existing.** Incomplete retrieval or missing baseline must
  not be treated as proof of absence **or** as proof of prior existence.

Missing baseline and incomplete retrieval (Phase C5.1 / C5.3.1)
---------------------------------------------------------------
These are distinct package signals — do not conflate them. Both are
**fail-closed inspection adequacy** flags, not “no budget drops only” and not
requirement-satisfaction scores.

- ``retrieval_complete`` — True only when usable retrieval terms existed, no
  decisive budget/owned-sharing losses occurred, (when the PR has changed
  files) at least one fulfilment-oriented item was selected
  (``_item_fulfilment_capable``), and every PR changed path has a
  **content-bearing** diff-inspection result (C5.3.2.1 / C5.3.2.3 ledger):
  ``no_term_overlap`` after scoring usable content, or a DIFF
  ``candidate_created`` / selected / budget_omitted. Unresolved paths and
  paths with only ``no_diff_body`` / ``excerpt_empty`` fail-close. Explicit
  ``no_term_overlap`` alone does **not**. Does **not** encode baseline
  availability. One fulfilment item does **not** prove all changed paths were
  adequately inspected. Residual risk: lexical miss of a relevant path.
- ``baseline_complete`` — True only when a base map was available **and** at
  least one package item is baseline-eligible via confirmed
  ``pre_existing``/``unchanged`` novelty (``_baseline_item_eligible``). A
  non-empty ``base_map`` alone is insufficient. Unavailable baseline vs
  available-but-no-usable-item are both ``False``, with distinct limitations.
  Missing baseline is **not** proof of missing current implementation.
- ``pr_change_inspection_complete`` — True only when every PR changed path
  received a content-bearing diff inspection. Independent of
  ``retrieval_complete``.
- ``baseline_candidate_inspection_complete`` — True only when every eligible
  baseline source path from the repository inventory has inspected contents.
  An inventory listing is not inspection. Independent of ``baseline_complete``.
- ``behavioural_covering_found`` — True only when inspected baseline excerpts
  establish the requested behaviour. Missing baseline evidence is never proof
  that the behaviour does not exist.

- No base map: package limitations must record that novelty cannot be confirmed
  against the base branch; item novelty should be ``unknown`` where comparison
  is impossible; ``baseline_complete=False``.
- ``retrieval_complete=False``, ``baseline_complete=False``, or omitted
  evidence: must not be used as proof that behaviour does not exist (absence).
  Baseline recovery and preexisting claims remain constrained by eligible
  preexisting/unchanged items with confirmed novelty — not by ``unknown`` alone.
- Phase C5.2 / C5.2.2: ``not_implemented`` and ``partially_implements`` with
  ``missing_functionality`` under incomplete retrieval/baseline are rejected
  (absence unproven). Do not promote partial assessments to ``implements`` /
  ``modified`` by clearing missing claims; positive evidence alone is not
  proof of full requirement fulfilment. Rejected candidates fall through to
  deterministic prior / baseline recovery.
- Residual: lexical miss of a relevant path; intra-file windows may still omit
  implementing lines even when a candidate is content-bearing.
- C5.3.2.1 / C5.3.2.3 path ledger remains packaging-owned. DIFF
  ``selected``/``budget_omitted`` only — non-diff candidates on the same path
  do not count as diff inspection. Phase D1.2 also persists a structured
  snapshot on ``RequirementEvidencePackage.inspection_diagnostics``
  (inadequate path count + capped path list); limitation prose is retained.
- C5.3.3.1: multi-definition selection counts, window/region omissions, and
  ``_to_item`` clipping are recorded in package ``limitations`` **and**
  (D1.2) mirrored as event-count fields on ``inspection_diagnostics``. They do
  **not** automatically fail-close ``retrieval_complete`` (omission ≠ relevance).
  Counters are accumulated event sums across packaging passes, not unique
  definition counts. ``inspection_diagnostics is None`` means unavailable /
  legacy; a present object with zeros means observed with no omissions.

Evidence-kind eligibility matrix (contract)
-------------------------------------------
| Kind                 | Typical novelty                         | Notes |
| -------------------- | --------------------------------------- | ----- |
| ``diff``             | ``introduced_by_pr``                    | Added/changed hunks; not alone fulfilment of a requirement. |
| ``baseline_source``  | ``pre_existing`` / ``unchanged``        | Base revision; never fulfilment-capable. |
| ``head_source``      | ``pre_existing`` on modified files; ``introduced_by_pr`` for new files or changed-region excerpts; else ``unknown`` | Whole-file head of a modified file is not ``introduced_by_pr``. |
| ``changed_symbol``   | ``introduced_by_pr`` (added); ``removed_by_pr`` (deleted); ``pre_existing`` (modified — not newly introduced behaviour) | Never fulfilment-capable by kind. |
| ``test``             | via head/base comparison (``_head_novelty``) | Fulfilment-capable only with relevant assertions; discovery-only is supporting. |
| ``neighbour_context``| via ``_definition_novelty`` / links     | Supporting / behaviour-link context; not fulfilment-capable. |
| ``dependency``       | usually supporting                      | Not fulfilment-capable. |

Definition excerpts (AST/text windows) follow ``_definition_novelty``: modified
definitions stay ``pre_existing``; PR-introduced statements are separate
changed-region / diff items labeled ``introduced_by_pr``.

Consumers that must follow this contract
----------------------------------------
Writers: ``requirement_evidence_windowing`` (``_definition_novelty``,
``_definition_scoped_excerpt``, ``_changed_definition_region``),
``requirement_evidence_packaging`` (diff/symbol/snapshot/test/behaviour-link
candidates, ``_head_novelty``, ``_symbol_novelty``), retrieval facade re-exports.

Derived: ``scope_assessment_utils._item_fulfilment_capable``,
``_catalogue_entry_from_package_item``, ``_package_catalogue``,
``_baseline_item_eligible``, ``_package_selection_notes``.

Consumers: ``scope_llm_judge._package_prompt``; ``scope_assessment_gate``
(fulfilment / preexisting / behavioural-delta keyed off catalogue novelty);
``scope_assessment_resolution``; ``scope_baseline_recovery``;
``scope_validation_llm`` orchestration; PoC dashboard evidence ``novelty``
field and (D1.2) completeness / ``inspection_diagnostics`` pass-through.
Legacy spine ``_evidence_catalogue`` has no novelty — not an authority.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from app.change_intelligence.schemas.context import CanonicalContext


class EvidenceItemKind(StrEnum):
    """Kind of fragment in a Phase-2 requirement evidence package.

    Novelty semantics differ by kind; see module novelty contract. Kind alone
    does not determine novelty, and novelty alone does not determine fulfilment.
    """

    DIFF = "diff"
    BASELINE_SOURCE = "baseline_source"
    HEAD_SOURCE = "head_source"
    CHANGED_SYMBOL = "changed_symbol"
    DEPENDENCY = "dependency"
    TEST = "test"
    NEIGHBOUR_CONTEXT = "neighbour_context"


class EvidenceNovelty(StrEnum):
    """Canonical novelty of a retrieved excerpt relative to the PR base.

    Stored on ``RetrievedEvidenceItem.novelty``. Wire values are stable; do not
    rename. See module docstring for the frozen C1 contract (kind matrix,
    baseline/head rules, and distinctions from fulfilment).
    """

    PRE_EXISTING = "pre_existing"
    INTRODUCED_BY_PR = "introduced_by_pr"
    REMOVED_BY_PR = "removed_by_pr"
    UNCHANGED = "unchanged"
    UNKNOWN = "unknown"


class EvidenceSelectionReason(StrEnum):
    CHANGED_DIFF_MATCH = "changed_diff_match"
    BASELINE_IMPLEMENTATION = "baseline_implementation"
    HEAD_IMPLEMENTATION = "head_implementation"
    SYMBOL_CHANGE = "symbol_change"
    DEPENDENCY_SUPPORTING = "dependency_supporting"
    TEST_ASSERTION = "test_assertion"
    TEST_PATH_MATCH = "test_path_match"
    NEIGHBOUR_CONTEXT = "neighbour_context"
    LANGUAGE_DIFF_TEXT = "language_diff_text"


class RetrievedEvidenceItem(CanonicalContext):
    """One retrieved evidence fragment tied to a requirement.

    ``novelty`` is the canonical EvidenceNovelty classification for this
    fragment (Phase C1). Downstream stages must consume this field rather than
    re-deriving a competing novelty label.
    """

    evidence_id: str = Field(min_length=1)
    kind: EvidenceItemKind
    path: str = Field(min_length=1)
    revision_role: Literal["base", "head", "diff", "n/a"] = "n/a"
    excerpt: str = Field(min_length=1)
    start_line: int | None = Field(default=None, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    symbol_name: str | None = None
    symbol_stable_key: str | None = None
    selection_reason: EvidenceSelectionReason
    selection_explanation: str = Field(min_length=1)
    novelty: EvidenceNovelty = EvidenceNovelty.UNKNOWN
    language: str | None = None
    language_capability: str | None = None
    supporting_only: bool = False
    assertions: list[str] = Field(default_factory=list)
    relevance_score: int = Field(default=0, ge=0)


class RequirementInspectionDiagnostics(CanonicalContext):
    """Structured packaging inspection diagnostics (Phase D1.2).

    Snapshotted from the packaging-time ``_ChangedPathLedger`` and
    ``_IntraFileOmissionNotes``. Not a second completeness authority —
    ``retrieval_complete`` / ``baseline_complete`` remain top-level package
    fields. Intra-file counters are accumulated event counts across packaging
    passes, not unique-definition counts. ``inadequate_changed_path_count`` is
    the full ledger total; ``inadequate_changed_paths`` is capped for the wire.
    """

    inadequate_changed_path_count: int = Field(default=0, ge=0)
    # Capped preview of inadequate paths (count above is uncapped total).
    inadequate_changed_paths: list[str] = Field(default_factory=list)
    definitions_discovered: int = Field(default=0, ge=0)
    definitions_term_matching: int = Field(default=0, ge=0)
    definitions_selected: int = Field(default=0, ge=0)
    definitions_term_matching_unselected: int = Field(default=0, ge=0)
    window_regions_omitted: int = Field(default=0, ge=0)
    changed_regions_compressed: int = Field(default=0, ge=0)
    relevant_excerpt_omissions: int = Field(default=0, ge=0)
    to_item_clips: int = Field(default=0, ge=0)


class RequirementEvidencePackage(CanonicalContext):
    """Per-acceptance-criterion (or functional requirement) evidence package."""

    schema_version: str = "2.0"
    requirement_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    source_kind: str = Field(min_length=1)
    items: list[RetrievedEvidenceItem] = Field(default_factory=list)
    omitted_evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    # C5.1 / C5.3.1: repository inspection adequacy (not baseline; not
    # “no budget drops” alone). Default False: do not invent completeness.
    retrieval_complete: bool = False
    # C5.1 / C5.3.1: usable baseline-eligible evidence inspected (not merely
    # a non-empty base_map). Default False: never silently complete.
    baseline_complete: bool = False
    # Independent inspection/proof states. None = not observed / legacy.
    # Do not substitute retrieval_complete or baseline_complete for these.
    pr_change_inspection_complete: bool | None = None
    baseline_candidate_inspection_complete: bool | None = None
    behavioural_covering_found: bool | None = None
    # Decisive changed content (hunks and changed-function bodies) was packaged.
    changed_content_complete: bool | None = None
    # Neighbour or baseline context was omitted by budget.
    context_omitted: bool | None = None
    # D1.2: structured path/intra-file diagnostics. None = legacy / not observed.
    inspection_diagnostics: RequirementInspectionDiagnostics | None = None
    direct_evidence_count: int = Field(default=0, ge=0)
    supporting_evidence_count: int = Field(default=0, ge=0)
    explanation: str = Field(default="")
