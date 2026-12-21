"""Documentation hunks serve the criteria of the code they document.

A docs hunk judged unrelated that references files or definitions introduced
by contributing hunks of the same pull request, and nothing introduced by
unrelated hunks, serves the criteria those contributing hunks serve.
"""

from __future__ import annotations

import re
from dataclasses import replace

from app.change_intelligence.analysis.hunk_inventory import DiffHunk
from app.change_intelligence.analysis.hunk_scope_verdict import (
    HunkAttribution,
    is_test_hunk,
)

DOCUMENTS_INTRODUCED_CODE_REASON = (
    "the documentation hunk describes only code introduced by hunks that serve these criteria"
)

_DEFINITION = re.compile(
    r"^[+]\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|func|fn)\s+([A-Za-z_]\w*)"
)
_MIN_NAME = 4


def _introduced(hunk: DiffHunk) -> set[str]:
    names = {
        match.group(1)
        for line in hunk.added_lines
        if (match := _DEFINITION.match(line)) and len(match.group(1)) >= _MIN_NAME
        and not match.group(1).startswith("_")
    }
    if hunk.old_start == 0 and not hunk.removed_lines:
        names.add(hunk.path)
    return names


def _references(text: str, names: set[str]) -> set[str]:
    return {
        name
        for name in names
        if (name in text if "/" in name else re.search(rf"\b{re.escape(name)}\b", text))
    }


def inherit_documentation_roles(
    attributions: list[HunkAttribution], hunks: list[DiffHunk]
) -> tuple[list[HunkAttribution], list[dict[str, str]]]:
    by_id = {hunk.hunk_id: hunk for hunk in hunks}
    serves_by_name: dict[str, set[str]] = {}
    unrelated_names: set[str] = set()
    for item in attributions:
        hunk = by_id.get(item.hunk_id)
        if hunk is None or is_test_hunk(item) or hunk.path_kind == "docs":
            continue
        names = _introduced(hunk)
        if item.role in {"implements", "supports"} and item.serves_criteria:
            for name in names:
                serves_by_name.setdefault(name, set()).update(item.serves_criteria)
        elif item.role == "unrelated":
            unrelated_names |= names
    rows: list[HunkAttribution] = []
    notes: list[dict[str, str]] = []
    for item in attributions:
        hunk = by_id.get(item.hunk_id)
        if not (item.judged and item.role == "unrelated" and hunk and hunk.path_kind == "docs"):
            rows.append(item)
            continue
        text = "\n".join(line[1:] for line in hunk.added_lines)
        documented = _references(text, set(serves_by_name))
        if not documented or _references(text, unrelated_names - set(serves_by_name)):
            rows.append(item)
            continue
        criteria = tuple(sorted({c for name in documented for c in serves_by_name[name]}))
        notes.append(
            {
                "hunk_id": item.hunk_id,
                "from_role": item.role,
                "to_role": "supports",
                "reason": DOCUMENTS_INTRODUCED_CODE_REASON,
            }
        )
        rows.append(replace(item, role="supports", serves_criteria=criteria))
    return rows, notes
