"""Detect hunks that only move or rename existing code.

A non-test hunk is behaviour-preserving when every significant line it adds
was removed elsewhere in the pull request and every significant line it
removes was added elsewhere, after applying the renames the pull request
itself declares (a definition removed and re-added under a new name with the
same signature). Imports, comments, blank lines and lone string literals are
not significant.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace

from app.change_intelligence.analysis.hunk_inventory import (
    DiffHunk,
    is_import_or_export_line,
)
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    is_test_file_path,
)

BEHAVIOUR_PRESERVING_REASON = (
    "the hunk only moves or renames code that exists elsewhere in this pull request "
    "(behaviour-preserving), which is not contribution"
)

_DECLARATION = re.compile(
    r"^(?P<lead>(?:export\s+)?(?:async\s+)?(?:def|class|function|func|fn)\s+)"
    r"(?P<name>[A-Za-z_]\w*)(?P<rest>.*)$"
)
_COMMENT = re.compile(r"^(?:#|//|/\*|\*)")
_STRING_ONLY = re.compile(r"""^[rbuf]{0,2}(?:\"\"\"|'''|"|').*$""", re.IGNORECASE)
_PUNCTUATION_ONLY = re.compile(r"^[\s()\[\]{},;:]*$")


def _bare(line: str) -> str:
    text = line[1:] if line[:1] in {"+", "-"} else line
    return " ".join(text.split())


def _significant(line: str) -> str | None:
    bare = _bare(line)
    if (
        not bare
        or _PUNCTUATION_ONLY.match(bare)
        or _COMMENT.match(bare)
        or _STRING_ONLY.match(bare)
        or is_import_or_export_line(bare)
    ):
        return None
    return bare


def declared_renames(hunks: Iterable[DiffHunk]) -> dict[str, str]:
    """Old→new names of definitions removed and re-added with the same signature in one file."""
    removed: dict[str, dict[str, str]] = {}
    added: dict[str, dict[str, str]] = {}
    for hunk in hunks:
        for lines, store in ((hunk.removed_lines, removed), (hunk.added_lines, added)):
            for line in lines:
                match = _DECLARATION.match(_bare(line))
                if match:
                    key = match.group("lead") + "\0" + match.group("rest")
                    store.setdefault(hunk.path, {}).setdefault(key, match.group("name"))
    renames: dict[str, str] = {}
    for path, old_by_key in removed.items():
        new_by_key = added.get(path, {})
        for key, old in old_by_key.items():
            new = new_by_key.get(key)
            if new and new != old:
                renames[old] = new
    return renames


def _rename(text: str, renames: dict[str, str]) -> str:
    if not renames:
        return text
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, renames)) + r")\b")
    return pattern.sub(lambda match: renames[match.group(1)], text)


def behaviour_preserving_hunks(hunks: list[DiffHunk]) -> set[str]:
    """Ids of non-test hunks whose changes only move or rename existing code."""
    source = [hunk for hunk in hunks if not is_test_file_path(hunk.path, hunk.path_kind)]
    renames = declared_renames(source)
    added_by_hunk: dict[str, Counter[str]] = {}
    removed_by_hunk: dict[str, Counter[str]] = {}
    all_added: Counter[str] = Counter()
    all_removed: Counter[str] = Counter()
    for hunk in source:
        added = Counter(item for line in hunk.added_lines if (item := _significant(line)))
        removed = Counter(
            _rename(item, renames)
            for line in hunk.removed_lines
            if (item := _significant(line))
        )
        added_by_hunk[hunk.hunk_id] = added
        removed_by_hunk[hunk.hunk_id] = removed
        all_added.update(added)
        all_removed.update(removed)
    preserving: set[str] = set()
    for hunk in source:
        added = added_by_hunk[hunk.hunk_id]
        removed = removed_by_hunk[hunk.hunk_id]
        if not added and not removed:
            continue
        moved_in = all(all_removed[line] >= count for line, count in added.items())
        moved_out = all(all_added[line] >= count for line, count in removed.items())
        if moved_in and moved_out:
            preserving.add(hunk.hunk_id)
    return preserving


def veto_behaviour_preserving(
    attributions: list[HunkAttribution], preserving: set[str]
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    """Judged implements/supports on a behaviour-preserving hunk becomes unrelated (recorded)."""
    rows: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        if item.judged and item.hunk_id in preserving and item.role in {"implements", "supports"}:
            notes.append(
                {
                    "hunk_id": item.hunk_id,
                    "from_role": item.role,
                    "to_role": "unrelated",
                    "reason": BEHAVIOUR_PRESERVING_REASON,
                }
            )
            rows.append(
                replace(item, role="unrelated", serves_criteria=(), evidence_by_criterion=())
            )
        else:
            rows.append(item)
    return rows, notes
