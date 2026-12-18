"""Requirement evidence windowing — definition-scoped excerpts and line selection.

Selects and truncates source/diff excerpts for retrieval. Does not build
requirement evidence packages or allocate package budgets.

Phase C5.3.3.1 — intra-file omission bookkeeping
------------------------------------------------
Optional ``_IntraFileOmissionNotes`` collectors record mechanical counts for
multi-definition selection, window/region omissions, and caller-side clipping.
Omitted content is not assumed relevant; completeness is not fail-closed here.
"""

from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass
from typing import Any

from app.change_intelligence.schemas.requirement_evidence import EvidenceNovelty


@dataclass
class _IntraFileOmissionNotes:
    """Accumulates mechanical intra-file omission signals (C5.3.3.1)."""

    definitions_discovered: int = 0
    definitions_term_matching: int = 0
    definitions_selected: int = 0
    definitions_term_matching_unselected: int = 0
    window_regions_omitted: int = 0
    changed_regions_compressed: int = 0
    relevant_excerpt_omissions: int = 0
    to_item_clips: int = 0

    def record_definition_selection(
        self,
        *,
        discovered: int,
        term_matching: int,
        selected: int,
    ) -> None:
        self.definitions_discovered += max(0, discovered)
        self.definitions_term_matching += max(0, term_matching)
        self.definitions_selected += max(0, selected)
        unselected = max(0, term_matching - selected)
        self.definitions_term_matching_unselected += unselected

    def limitation_lines(self) -> list[str]:
        """Human-readable limitations for package metadata (not fail-closed)."""
        lines: list[str] = []
        if self.definitions_term_matching_unselected > 0:
            lines.append(
                "Intra-file definition selection: "
                f"discovered={self.definitions_discovered}, "
                f"term_matching={self.definitions_term_matching}, "
                f"selected={self.definitions_selected}, "
                f"term_matching_unselected={self.definitions_term_matching_unselected}. "
                "Unselected term-matching definitions were not packaged; "
                "omission is not proof they are requirement-relevant."
            )
        if self.window_regions_omitted > 0:
            lines.append(
                f"Intra-definition windowing omitted {self.window_regions_omitted} "
                "region(s) under excerpt character limits; omitted regions are not "
                "assumed to contain decisive implementation."
            )
        if self.changed_regions_compressed > 0:
            lines.append(
                f"Changed-definition region compression applied "
                f"{self.changed_regions_compressed} time(s) to fit excerpt limits; "
                "some changed statement blocks may be absent from the excerpt."
            )
        if self.relevant_excerpt_omissions > 0:
            lines.append(
                f"Diff/source excerpt selection omitted lines on "
                f"{self.relevant_excerpt_omissions} pass(es) under character limits; "
                "omission is mechanical, not a relevance judgment."
            )
        if self.to_item_clips > 0:
            lines.append(
                f"Final evidence packaging clipped {self.to_item_clips} excerpt(s) "
                "to max_excerpt_chars; clipping is not classified as incomplete "
                "retrieval by itself."
            )
        return lines

_DEF_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?m)^(?P<indent>[ \t]*)(?:async\s+)?def\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\("
    ),
    re.compile(
        r"(?m)^(?P<indent>[ \t]*)(?:export\s+)?(?:async\s+)?function\s+"
        r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\("
    ),
    re.compile(
        r"(?m)^(?P<indent>[ \t]*)(?:export\s+)?(?:const|let|var)\s+"
        r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?(?:function\s*)?\("
    ),
)


_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "into",
        "onto",
        "are",
        "was",
        "were",
        "been",
        "being",
        "must",
        "should",
        "can",
        "could",
        "would",
        "will",
        "has",
        "have",
        "had",
        "after",
        "before",
        "when",
        "where",
        "which",
        "their",
        "they",
        "them",
        "there",
        "each",
        "every",
        "all",
        "any",
        "not",
        "only",
        "also",
        "such",
        "than",
        "then",
        "its",
        "a",
        "an",
        "of",
        "to",
        "in",
        "on",
        "is",
        "by",
        "as",
        "or",
        "at",
        "via",
        "be",
    }
)



def retrieval_terms(text: str) -> set[str]:
    """Domain-agnostic tokenisation for requirement↔code retrieval."""
    expanded = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    expanded = re.sub(r"[_.\\/:\-]+", " ", expanded)
    tokens = {
        token
        for token in re.findall(r"[a-z][a-z0-9]{2,}", expanded.lower())
        if token not in _STOPWORDS
    }
    # Light morphology so related criteria ("borrow"/"borrowing", "book"/"books")
    # retrieve the same implementation evidence without domain dictionaries.
    variants: set[str] = set()
    for token in tokens:
        if token.endswith("ing") and len(token) > 5:
            stem = token[:-3]
            if len(stem) >= 3 and stem not in _STOPWORDS:
                variants.add(stem)
            if stem.endswith("y") and len(stem) > 3:
                variants.add(stem[:-1] + "ie")
        if token.endswith("ied") and len(token) > 4:
            variants.add(token[:-3] + "y")
        if token.endswith("ed") and len(token) > 4:
            stem = token[:-2]
            if len(stem) >= 3 and stem not in _STOPWORDS:
                variants.add(stem)
        if token.endswith("es") and len(token) > 4:
            variants.add(token[:-2])
        elif token.endswith("s") and len(token) > 3:
            variants.add(token[:-1])
    return tokens | variants



def _definition_scoped_excerpt(
    *,
    path: str,
    body: str,
    peer_body: str | None,
    terms: set[str],
    changed_paths: set[str],
    max_chars: int,
    prefer_revision: str,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> tuple[str | None, str | None, EvidenceNovelty | None]:
    """Prefer a named definition when requirement terms hit that definition.

    Full AST definitions are extracted first; when they exceed ``max_chars``,
    a decision-region window (conditions, raises, returns, helper calls) is
    selected instead of truncating mid-docstring or mid-statement.
    """
    if not terms:
        return None, None, None
    best_name: str | None = None
    best_full: str | None = None
    best_score = 0
    discovered_names = _iter_definition_names(body)
    term_matching = 0
    # Extract complete definitions without early character truncation so
    # decision-region selection can see the full suite.
    extract_limit = max(max_chars * 4, 8_000)
    for name in discovered_names:
        definition = _extract_named_definition(body, name, max_chars=extract_limit)
        if not definition:
            continue
        score = _score_blob(f"{name}\n{definition}", terms)
        if score <= 0:
            continue
        term_matching += 1
        if score > best_score:
            best_score = score
            best_name = name
            best_full = definition
    selected = 1 if best_name and best_full else 0
    if omission_notes is not None and (discovered_names or term_matching):
        omission_notes.record_definition_selection(
            discovered=len(discovered_names),
            term_matching=term_matching,
            selected=selected,
        )
    if not best_name or not best_full:
        return None, None, None
    peer_fn = (
        _extract_named_definition(peer_body, best_name, max_chars=extract_limit)
        if peer_body
        else None
    )
    used_changed_region = False
    if prefer_revision == "head" and peer_fn and _normalize_code(peer_fn) != _normalize_code(
        best_full
    ):
        # Prefer PR-introduced decision regions within the modified definition.
        changed = _changed_definition_region(
            peer_fn,
            best_full,
            max_chars=max_chars,
            terms=terms,
            omission_notes=omission_notes,
        )
        if changed and len(changed.strip()) >= 40:
            best_excerpt = changed
            used_changed_region = True
        else:
            best_excerpt = _prefer_relevant_definition_window(
                best_full, terms, max_chars, omission_notes=omission_notes
            )
    else:
        best_excerpt = _prefer_relevant_definition_window(
            best_full, terms, max_chars, omission_notes=omission_notes
        )
    if prefer_revision == "base":
        novelty = _definition_novelty(
            path=path,
            base_fn=best_full,
            head_fn=peer_fn,
            changed_paths=changed_paths,
        )
    else:
        novelty = (
            EvidenceNovelty.INTRODUCED_BY_PR
            if used_changed_region
            else _definition_novelty(
                path=path,
                base_fn=peer_fn,
                head_fn=best_full,
                changed_paths=changed_paths,
            )
        )
    return best_excerpt, best_name, novelty



_DECISION_LINE_RE = re.compile(
    r"\b(if|elif|else|raise|throw|return|assert)\b|[<>]=?|==|!=|\bnot\b",
    flags=re.I,
)



def _line_decision_weight(line: str, terms: set[str]) -> int:
    """Score a source line for requirement-relevant decision content."""
    stripped = line.strip()
    if not stripped or stripped.startswith(('"""', "'''", "#")):
        return 0
    # Args/Returns docstring field labels are not behaviour-bearing.
    if re.match(r"^(Args|Arguments|Returns|Raises|Params|Parameters)\s*:", stripped):
        return 0
    weight = _score_blob(line, terms) * 4
    if _DECISION_LINE_RE.search(line):
        weight += 5
    if re.search(r"\b(raise|throw)\b", line, flags=re.I):
        weight += 4
    if re.search(r"[<>]=?|==|!=", line):
        weight += 3
    if re.search(r"\breturn\b", line, flags=re.I):
        weight += 2
    # Prefer state-update / restoration action lines over signature padding.
    if re.search(
        r"(?i)(\+\s*1\b|\+=\s*1\b|\bdelta\b|available\w*|UPDATE\b|\bSET\b|"
        r"adjust_\w+|increas\w*|decreas\w*|restor\w*)",
        line,
    ):
        weight += 5
    if "(" in line and ")" in line and not stripped.startswith(("def ", "class ", "async def ")):
        weight += 1
    if stripped.startswith(("def ", "async def ", "class ")):
        weight += 1
    return weight



def _expand_to_statement_block(lines: list[str], index: int) -> set[int]:
    """Expand a line index to a complete indented statement / control-flow block."""
    if index < 0 or index >= len(lines):
        return set()
    chosen = {index}
    # Include a short header of preceding context (assignment feeding a guard).
    for back in range(1, 4):
        prev = index - back
        if prev < 0:
            break
        prev_line = lines[prev].strip()
        if not prev_line or prev_line.startswith(('"""', "'''", "#")):
            break
        chosen.add(prev)
        if prev_line.startswith(("if ", "elif ", "else:", "for ", "while ", "try:", "with ")):
            break
        if not prev_line.endswith(("=", ":", "\\")) and "(" not in prev_line:
            break
    base_indent = len(lines[index]) - len(lines[index].lstrip(" \t"))
    # Consume the suite of an if/elif/else/for/while/try when the anchor is a header.
    header = lines[index].lstrip(" \t")
    if header.startswith(
        ("if ", "elif ", "else:", "for ", "while ", "try:", "except", "finally:", "with ")
    ) or header.endswith(":"):
        for cursor in range(index + 1, len(lines)):
            line = lines[cursor]
            if not line.strip():
                chosen.add(cursor)
                continue
            indent = len(line) - len(line.lstrip(" \t"))
            if indent <= base_indent:
                # Keep a peer elif/else attached to the same if-chain.
                peer = line.lstrip(" \t")
                if peer.startswith(("elif ", "else:", "except", "finally:")) and indent == base_indent:
                    chosen.add(cursor)
                    base_indent = indent
                    continue
                break
            chosen.add(cursor)
    else:
        # Keep a few following lines so raise/return stays with its condition.
        for cursor in range(index + 1, min(len(lines), index + 6)):
            line = lines[cursor]
            if not line.strip():
                chosen.add(cursor)
                continue
            indent = len(line) - len(line.lstrip(" \t"))
            if indent < base_indent:
                break
            chosen.add(cursor)
            if indent == base_indent and not line.rstrip().endswith(("\\", ",", "(", "{", "[")):
                break
    return chosen



def _prefer_relevant_definition_window(
    definition: str,
    terms: set[str],
    max_chars: int,
    *,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> str:
    """Keep complete short defs; for long defs prefer decision/control-flow regions."""
    text = definition.strip()
    if not text:
        return text
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    if len(lines) <= 2:
        clipped = text[:max_chars]
        if omission_notes is not None and len(text) > max_chars:
            omission_notes.window_regions_omitted += 1
        return clipped

    # Signature / preamble lines (through the closing ``):`` of the def).
    preamble: set[int] = set()
    for index, line in enumerate(lines[:12]):
        preamble.add(index)
        code = line.split("#", 1)[0].rstrip()
        if code.endswith(":") and index > 0:
            break

    weights = [
        (_line_decision_weight(line, terms), index) for index, line in enumerate(lines)
    ]
    chosen: set[int] = set(preamble)
    omitted_regions = 0
    for weight, index in sorted(weights, key=lambda item: (-item[0], item[1])):
        if weight <= 0 and index not in preamble:
            continue
        block = _expand_to_statement_block(lines, index)
        trial = chosen | block
        rendered = "\n".join(lines[i] for i in sorted(trial))
        if len(rendered) <= max_chars:
            chosen = trial
        else:
            omitted_regions += 1
            if index in chosen:
                continue
            # Stop adding lower-weight regions once budget is exhausted.
            if weight < 5:
                break
    if omission_notes is not None and omitted_regions:
        omission_notes.window_regions_omitted += omitted_regions
    rendered = "\n".join(lines[i] for i in sorted(chosen))
    if not rendered.strip():
        return text[:max_chars]
    if omitted_regions and len(rendered) < max_chars - 40:
        rendered = (
            rendered.rstrip()
            + "\n# … [non-decision lines omitted to preserve condition/action regions] …"
        )
    return rendered[:max_chars]



def _behaviour_relevance_score(
    *,
    term_hit: int,
    call_hit: bool,
    priority_call: bool,
    reads_hit: bool,
    writes_hit: bool,
    introduced_tie: bool,
    baseline_protected: bool = False,
) -> int:
    """Deterministic relevance rank for behaviour-link definitions."""
    score = 4 + (term_hit * 4)
    if priority_call:
        score += 32
    elif call_hit:
        score += 14
    if writes_hit:
        score += 18
    if reads_hit:
        score += 12
    if introduced_tie:
        score += 14
    if priority_call and (reads_hit or writes_hit):
        score += 6
    # Unchanged callees / state-linked defs must outrank incidental getters.
    if baseline_protected:
        score += 22
    return score



def _strip_diff_prefix(line: str) -> str:
    if line.startswith(("+++", "---")):
        return line
    if line.startswith(("+", "-")):
        return line[1:]
    return line



def _iter_code_lines(blob: str, *, prefer_added: bool = False) -> list[str]:
    lines: list[str] = []
    for line in blob.splitlines():
        if line.startswith(("@@", "diff ", "index ")):
            continue
        if prefer_added and line.startswith("-") and not line.startswith("---"):
            continue
        lines.append(_strip_diff_prefix(line))
    return lines



def _iter_definition_names(source: str) -> list[str]:
    names: list[str] = []
    for pattern in _DEF_PATTERNS:
        for match in pattern.finditer(source):
            name = match.group("name")
            if name not in names:
                names.append(name)
    return names



def _extract_named_definition(
    source: str, name: str, *, max_chars: int = 2_400
) -> str | None:
    """Extract a named function/method including full suite (static text only).

    Prefers Python AST spans so multi-line signatures are not truncated at the
    closing ``) -> …:`` line. Falls back to parenthesis-aware text extraction
    for other languages / unparsable sources.
    """
    if not source or not name:
        return None
    extracted = _extract_named_definition_ast(source, name, max_chars=max_chars)
    if extracted:
        return extracted
    return _extract_named_definition_text(source, name, max_chars=max_chars)



def _extract_named_definition_ast(
    source: str, name: str, *, max_chars: int
) -> str | None:
    try:
        import ast
    except ImportError:  # pragma: no cover
        return None
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None

    target = name.lower()
    lines = source.splitlines()

    def _span_for(node: ast.AST) -> str | None:
        lineno = getattr(node, "lineno", None)
        end_lineno = getattr(node, "end_lineno", None)
        if not isinstance(lineno, int) or not isinstance(end_lineno, int):
            return None
        start = lineno
        decorators = getattr(node, "decorator_list", None) or []
        if decorators:
            deco_lines = [
                deco.lineno
                for deco in decorators
                if isinstance(getattr(deco, "lineno", None), int)
            ]
            if deco_lines:
                start = min(deco_lines)
        chunk = "\n".join(lines[start - 1 : end_lineno]).strip()
        return chunk[:max_chars] if chunk else None

    found: list[tuple[int, str]] = []

    class _Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.AST) -> None:  # noqa: N802
            self._consider(node)
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AST) -> None:  # noqa: N802
            self._consider(node)
            self.generic_visit(node)

        def _consider(self, node: ast.AST) -> None:
            node_name = getattr(node, "name", None)
            if not isinstance(node_name, str) or node_name.lower() != target:
                return
            rendered = _span_for(node)
            if rendered:
                found.append((getattr(node, "lineno", 0) or 0, rendered))

    _Visitor().visit(tree)
    if not found:
        return None
    found.sort(key=lambda item: item[0])
    return found[0][1]



def _extract_named_definition_text(
    source: str, name: str, *, max_chars: int
) -> str | None:
    """Text fallback that keeps multi-line signatures until the suite begins."""
    target = name.lower()
    for pattern in _DEF_PATTERNS:
        for match in pattern.finditer(source):
            if match.group("name").lower() != target:
                continue
            indent = match.group("indent")
            start = match.start()
            # Include immediately preceding decorators at the same indent.
            prefix_lines = source[:start].splitlines()
            deco_start = start
            for prior in reversed(prefix_lines):
                stripped = prior.lstrip(" \t")
                prior_indent = len(prior) - len(stripped)
                if not stripped:
                    deco_start -= len(prior) + 1
                    continue
                if prior_indent == len(indent) and stripped.startswith("@"):
                    deco_start -= len(prior) + 1
                    continue
                break
            lines = source[deco_start:].splitlines()
            if not lines:
                continue
            block = [lines[0]]
            paren_depth = lines[0].count("(") - lines[0].count(")")
            in_signature = paren_depth > 0 or not lines[0].rstrip().endswith(":")
            for line in lines[1:]:
                if in_signature:
                    block.append(line)
                    paren_depth += line.count("(") - line.count(")")
                    code = line.split("#", 1)[0].rstrip()
                    if paren_depth <= 0 and code.endswith(":"):
                        in_signature = False
                    if sum(len(item) + 1 for item in block) >= max_chars:
                        break
                    continue
                if not line.strip():
                    block.append(line)
                    continue
                line_indent = len(line) - len(line.lstrip(" \t"))
                stripped = line.lstrip(" \t")
                # Nested defs/classes stay inside the suite; only a peer or
                # outer definition at <= def indent ends the block.
                if line_indent <= len(indent) and not stripped.startswith(
                    ("@", "#", "//")
                ):
                    break
                block.append(line)
                if sum(len(item) + 1 for item in block) >= max_chars:
                    break
            rendered = "\n".join(block).strip()
            if rendered:
                return rendered[:max_chars]
    return None



def _normalize_code(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()



def _definition_novelty(
    *,
    path: str,
    base_fn: str | None,
    head_fn: str | None,
    changed_paths: set[str],
) -> EvidenceNovelty:
    """Classify definition-level novelty (C1 contract).

    When a definition exists in both revisions but differs, the head body still
    contains pre-existing statements. Mark it ``pre_existing`` and surface
    PR-introduced statements separately via diffs / changed-region excerpts
    (``_changed_definition_region`` / ``_definition_scoped_excerpt``). Missing
    comparable peers yield ``unknown`` rather than assuming introduction.
    """
    if base_fn and head_fn:
        if _normalize_code(base_fn) == _normalize_code(head_fn):
            return EvidenceNovelty.UNCHANGED
        # Modified definition: do not label the entire head body as introduced.
        return EvidenceNovelty.PRE_EXISTING
    if head_fn and not base_fn:
        return (
            EvidenceNovelty.INTRODUCED_BY_PR
            if path in changed_paths
            else EvidenceNovelty.UNKNOWN
        )
    if base_fn and not head_fn:
        return (
            EvidenceNovelty.REMOVED_BY_PR
            if path in changed_paths
            else EvidenceNovelty.PRE_EXISTING
        )
    return EvidenceNovelty.UNKNOWN



def _changed_definition_region(
    base_fn: str | None,
    head_fn: str | None,
    *,
    max_chars: int,
    terms: set[str] | None = None,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> str | None:
    """Extract PR-introduced statement regions within a modified definition.

    Expanded to complete control-flow / statement blocks so a condition stays
    attached to its raise/return/action rather than being truncated mid-suite.
    """
    if not base_fn or not head_fn:
        return None
    if _normalize_code(base_fn) == _normalize_code(head_fn):
        return None
    base_lines = base_fn.splitlines()
    head_lines = head_fn.splitlines()
    matcher = difflib.SequenceMatcher(a=base_lines, b=head_lines, autojunk=False)
    changed_indices: set[int] = set()
    for tag, _i1, _i2, j1, j2 in matcher.get_opcodes():
        if tag in {"insert", "replace"}:
            for index in range(j1, j2):
                changed_indices |= _expand_to_statement_block(head_lines, index)
    if not changed_indices:
        return None
    # Keep the signature for call/context orientation when available.
    preamble: set[int] = set()
    for index, line in enumerate(head_lines[:12]):
        preamble.add(index)
        code = line.split("#", 1)[0].rstrip()
        if code.endswith(":") and index > 0:
            break
    chosen = set(preamble) | changed_indices
    # Prefer requirement-term-aligned decision blocks when over budget.
    rendered = "\n".join(head_lines[i] for i in sorted(chosen))
    if len(rendered) <= max_chars:
        return rendered.strip() or None
    if omission_notes is not None:
        omission_notes.changed_regions_compressed += 1
    term_set = terms or set()
    weighted = sorted(
        (
            (
                _line_decision_weight(head_lines[i], term_set)
                + (20 if i in changed_indices else 0),
                i,
            )
            for i in chosen
        ),
        key=lambda item: (-item[0], item[1]),
    )
    kept: set[int] = set(preamble)
    for _weight, index in weighted:
        trial = kept | _expand_to_statement_block(head_lines, index)
        trial_text = "\n".join(head_lines[i] for i in sorted(trial))
        if len(trial_text) <= max_chars:
            kept = trial
    body = "\n".join(head_lines[i] for i in sorted(kept)).strip()
    return body[:max_chars] if body else None



def _line_range(excerpt: str, hint: int | None) -> tuple[int | None, int | None]:
    if hint is not None:
        lines = max(1, excerpt.count("\n") + 1)
        return hint, hint + lines - 1
    # Diff hunks often include @@ -a,b +c,d @@ markers.
    match = re.search(r"@@\s-\d+(?:,\d+)?\s\+(\d+)(?:,(\d+))?\s@@", excerpt)
    if match:
        start = int(match.group(1))
        span = int(match.group(2) or "1")
        return start, start + max(span, 1) - 1
    return None, None



def _score_blob(text: str, terms: set[str]) -> int:
    if not terms:
        return 0
    tokens = retrieval_terms(text)
    return len(tokens & terms)



def _relevant_excerpt(
    text: str,
    terms: set[str],
    max_chars: int,
    *,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> str | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    if len(cleaned) <= max_chars:
        return cleaned
    lines = cleaned.splitlines()
    if not terms:
        if omission_notes is not None and len(lines) > 40:
            omission_notes.relevant_excerpt_omissions += 1
        return "\n".join(lines[:40])[:max_chars]

    scores = [len(retrieval_terms(line) & terms) for line in lines]
    anchors = [index for index, score in enumerate(scores) if score > 0]
    if not anchors:
        # Keep changed-line previews for diffs.
        anchors = [
            index
            for index, line in enumerate(lines)
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        ][:5]
    if not anchors:
        if omission_notes is not None:
            omission_notes.relevant_excerpt_omissions += 1
        return cleaned[:max_chars]

    chosen: set[int] = set()
    for anchor in sorted(anchors, key=lambda index: (-scores[index], index)):
        for index in range(max(0, anchor - 1), min(len(lines), anchor + 2)):
            trial = chosen | {index}
            rendered = _render_lines(lines, trial)
            if len(rendered) <= max_chars:
                chosen = trial
        if len(_render_lines(lines, chosen)) >= max_chars:
            break
    if omission_notes is not None and chosen and len(chosen) < len(lines):
        omission_notes.relevant_excerpt_omissions += 1
    rendered = _render_lines(lines, chosen)
    return rendered or cleaned[:max_chars]



def _relevant_diff_excerpt(
    text: str,
    terms: set[str],
    max_chars: int,
    *,
    omission_notes: _IntraFileOmissionNotes | None = None,
) -> str | None:
    """Select diff evidence preferring complete PR-introduced (+) hunks.

    Term anchors alone can omit the comparison / raise / helper-call lines that
    related acceptance criteria need to reason about the same change. When the
    full diff fits the budget it is returned unchanged.
    """
    cleaned = text.strip()
    if not cleaned:
        return None
    if len(cleaned) <= max_chars:
        return cleaned

    lines = cleaned.splitlines()
    scores = [len(retrieval_terms(line) & terms) for line in lines]
    term_anchors = [index for index, score in enumerate(scores) if score > 0]
    added_anchors = [
        index
        for index, line in enumerate(lines)
        if line.startswith("+") and not line.startswith("+++")
    ]
    removed_anchors = [
        index
        for index, line in enumerate(lines)
        if line.startswith("-") and not line.startswith("---")
    ]

    chosen: set[int] = set()

    def _try_add(indices: list[int], *, radius: int) -> None:
        nonlocal chosen
        for anchor in indices:
            neighborhood = set(range(max(0, anchor - radius), min(len(lines), anchor + radius + 1)))
            for cursor in range(anchor, -1, -1):
                if lines[cursor].startswith("@@"):
                    neighborhood.add(cursor)
                    break
            trial = chosen | neighborhood
            if len(_render_lines(lines, trial)) <= max_chars:
                chosen = trial

    # Prefer decision-bearing added lines, then all net-new lines, then removals.
    decision_added = [
        index
        for index in added_anchors
        if _DECISION_LINE_RE.search(lines[index])
        or _score_blob(lines[index], terms) > 0
    ]
    _try_add(decision_added, radius=3)
    _try_add(added_anchors, radius=2)
    _try_add(removed_anchors, radius=1)
    _try_add(
        sorted(term_anchors, key=lambda index: (-scores[index], index)),
        radius=1,
    )

    if not chosen:
        return _relevant_excerpt(
            text, terms, max_chars, omission_notes=omission_notes
        )
    # Expand selected anchors to complete statement blocks within the budget.
    expanded: set[int] = set(chosen)
    for index in list(chosen):
        block = _expand_to_statement_block(
            [_strip_diff_prefix(line) for line in lines], index
        )
        # Map expanded plain-line indices back carefully — keep original indices.
        trial = chosen | {i for i in block if 0 <= i < len(lines)}
        if len(_render_lines(lines, trial)) <= max_chars:
            expanded = trial
    if omission_notes is not None and len(expanded) < len(lines):
        omission_notes.relevant_excerpt_omissions += 1
    rendered = _render_lines(lines, expanded)
    return rendered or cleaned[:max_chars]



def _render_lines(lines: list[str], chosen: set[int]) -> str:
    ordered = sorted(chosen)
    output: list[str] = []
    previous = -2
    for index in ordered:
        if index > previous + 1 and output:
            output.append("… [non-matching lines omitted] …")
        output.append(lines[index])
        previous = index
    return "\n".join(output)

