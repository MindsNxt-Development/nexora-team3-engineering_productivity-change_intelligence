"""Phase 8.2 Phase-2 — requirement-driven context and evidence retrieval.

Builds one evidence package per functional requirement from diffs, base/head
snapshots, symbols, dependencies, tests, and cross-function behaviour links
(helpers/callers and bidirectional state read↔write chains, including SQL
column tokens). Does not classify fulfilment.

This module is the compatibility facade. Windowing lives in
``requirement_evidence_windowing``; packaging lives in
``requirement_evidence_packaging``.
"""

from __future__ import annotations

from app.change_intelligence.analysis.requirement_evidence_packaging import (
    RetrievalLimits,
    _ATTR_CALL_RE,
    _CALL_NAME_RE,
    _CALL_NOISE,
    _CONTEXT_ONLY,
    _Candidate,
    _DEFAULT_MAX_ASSERTIONS,
    _DEFAULT_MAX_BASELINE,
    _DEFAULT_MAX_BEHAVIOUR_LINKS,
    _DEFAULT_MAX_DEPENDENCIES,
    _DEFAULT_MAX_DIFFS,
    _DEFAULT_MAX_EXCERPT_CHARS,
    _DEFAULT_MAX_HEAD,
    _DEFAULT_MAX_NEIGHBOURS,
    _DEFAULT_MAX_PACKAGE_CHARS,
    _DEFAULT_MAX_SYMBOLS,
    _DEFAULT_MAX_TESTS,
    _GENERIC_STATE_NOISE,
    _MAPPING_READ_RE,
    _MAPPING_WRITE_RE,
    _SPECULATIVE_STATE_SUFFIXES,
    _SQL_SET_ITEM_RE,
    _SQL_SET_RE,
    _SQL_WHERE_EQ_RE,
    _STATE_READ_RE,
    _STATE_WRITE_RE,
    _ASSERT_PATTERNS,
    _apply_budgets,
    _behaviour_link_candidates,
    _candidate_is_decisive,
    _candidate_paths,
    _capability_limitations,
    _collect_call_names,
    _collect_state_read_tokens,
    _collect_state_write_tokens,
    _definition_reads_state,
    _definition_state_tokens,
    _definition_tied_to_introduced_helpers,
    _definition_writes_state,
    _dependency_candidates,
    _diff_candidates,
    _diff_richness,
    _evidence_identity,
    _functional_requirements,
    _head_novelty,
    _is_usable_state_token,
    _language_meta,
    _package_for_requirement,
    _share_cross_requirement_evidence,
    _snapshot_candidates,
    _source_touches_state,
    _symbol_candidates,
    _symbol_novelty,
    _test_candidates,
    _to_item,
    build_requirement_evidence_packages,
    extract_assertions,
    relevant_assertions,
)
from app.change_intelligence.analysis.requirement_evidence_windowing import (
    _DECISION_LINE_RE,
    _DEF_PATTERNS,
    _STOPWORDS,
    _behaviour_relevance_score,
    _changed_definition_region,
    _definition_novelty,
    _definition_scoped_excerpt,
    _expand_to_statement_block,
    _extract_named_definition,
    _extract_named_definition_ast,
    _extract_named_definition_text,
    _iter_code_lines,
    _iter_definition_names,
    _line_decision_weight,
    _line_range,
    _normalize_code,
    _prefer_relevant_definition_window,
    _relevant_diff_excerpt,
    _relevant_excerpt,
    _render_lines,
    _score_blob,
    _strip_diff_prefix,
    retrieval_terms,
)

__all__ = [
    "RetrievalLimits",
    "build_requirement_evidence_packages",
    "extract_assertions",
    "relevant_assertions",
    "retrieval_terms",
]
