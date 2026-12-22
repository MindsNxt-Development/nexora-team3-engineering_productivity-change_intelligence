"""Per-criterion cases for implements_other_task.

A criterion that lists values names one case per value. A listed value is
covered only when a changed line lists that value as a quoted field name.
"""

from __future__ import annotations

import re

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_QUOTED = re.compile(r'"([A-Za-z_][A-Za-z0-9_]*)"')
_QUOTED_ONLY = re.compile(r'^"([A-Za-z_][A-Za-z0-9_]*)"$')


def criterion_cases(criterion: str) -> list[str]:
    """Distinct listed values named by the criterion, if it lists any."""
    text = criterion or ""
    listed = ""
    if ":" in text:
        listed = text.split(":", 1)[1]
    elif text.count(",") >= 2:
        listed = text
    if not listed:
        return []
    cases: list[str] = []
    for part in re.split(r"[,/]", listed):
        words = _WORD.findall(part)
        if len(words) == 1 and words[0] not in cases:
            cases.append(words[0])
    return cases if len(cases) >= 2 else []


def case_covered(case: str, lines: list[str]) -> bool:
    """True when a changed line lists the case as a quoted field name."""
    quoted = re.compile(rf'"{re.escape(case)}"')
    return any(quoted.search(line) for line in lines)


def column_names(line: str) -> list[str]:
    """Quoted field names when the line is a column list, not a test assertion."""
    names = _QUOTED.findall(line or "")
    if not names:
        return []
    residue = _QUOTED.sub("", line)
    residue = re.sub(r"^[^=]*=", "", residue.strip(), count=1)
    residue = re.sub(r"[\s,\[\]\(\)\{\}:]", "", residue)
    if residue:
        return []
    return names


def case_line(case: str, lines: list[str]) -> str:
    """Prefer the column-list line that names the case."""
    quoted = f'"{case}"'
    listed = [line for line in lines if quoted in line and case in column_names(line)]
    if listed:
        return listed[0]
    return next((line for line in lines if quoted in line), "")


def extra_listed_values(required: list[str], lines: list[str]) -> list[str]:
    """Quoted field names on column-list lines that the criterion did not list."""
    if not required:
        return []
    required_set = set(required)
    extras: list[str] = []
    for line in lines:
        names = column_names(line)
        if not names or not (required_set & set(names) or len(names) >= 1 and _QUOTED_ONLY.fullmatch(line.strip().rstrip(","))):
            continue
        if len(names) == 1 and not (required_set & set(names)) and sum(1 for item in lines if column_names(item)) < 2:
            continue
        for name in names:
            if name not in required_set and name not in extras:
                extras.append(name)
    return extras
