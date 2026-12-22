"""Detect real conflicts between two pull requests.

File overlap alone is not a conflict. A conflict is a textual clash
(overlapping or adjacent base-line ranges, or merge-tree), the same symbol
edited by both, or one pull request removing or renaming a symbol the other
still uses.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_IDENT = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


@dataclass(frozen=True)
class PullPatch:
    path: str
    patch: str


@dataclass(frozen=True)
class ConflictFact:
    kind: str
    path: str
    detail: str
    evidence: tuple[str, ...]


def hunk_ranges(patch: str) -> list[tuple[int, int]]:
    """Base-side line ranges covered by each hunk, inclusive."""
    ranges: list[tuple[int, int]] = []
    for line in (patch or "").splitlines():
        match = _HUNK.match(line)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2) or "1")
        end = start if count == 0 else start + count - 1
        ranges.append((start, end))
    return ranges


def ranges_touch(left: list[tuple[int, int]], right: list[tuple[int, int]]) -> bool:
    """True when any ranges overlap or sit on neighbouring lines."""
    for a_start, a_end in left:
        for b_start, b_end in right:
            if a_start <= b_end + 1 and b_start <= a_end + 1:
                return True
    return False


def patch_conflicts(current: list[PullPatch], other: list[PullPatch]) -> list[ConflictFact]:
    """Textual conflicts from hunk ranges and shared edited symbols."""
    facts: list[ConflictFact] = []
    other_by_path = {item.path: item for item in other}
    for item in current:
        peer = other_by_path.get(item.path)
        if peer is None:
            continue
        if ranges_touch(hunk_ranges(item.patch), hunk_ranges(peer.patch)):
            facts.append(
                ConflictFact(
                    kind="textual",
                    path=item.path,
                    detail="Hunks in the same file overlap or are adjacent.",
                    evidence=tuple(_changed_lines(item.patch)[:3]),
                )
            )
        shared = _edited_symbols(item.patch) & _edited_symbols(peer.patch)
        for name in sorted(shared):
            facts.append(
                ConflictFact(
                    kind="same_symbol",
                    path=item.path,
                    detail=f"Both pull requests edit {name}.",
                    evidence=(name,),
                )
            )
    return _unique(facts)


def semantic_conflicts(
    *,
    removed_or_renamed: set[str],
    other_text: str,
    other_removed_or_renamed: set[str],
    current_text: str,
    path: str,
) -> list[ConflictFact]:
    """One side removes or renames a name the other side still uses."""
    facts: list[ConflictFact] = []
    other_names = set(_IDENT.findall(other_text or ""))
    current_names = set(_IDENT.findall(current_text or ""))
    for name in sorted(removed_or_renamed & other_names):
        facts.append(
            ConflictFact(
                kind="semantic",
                path=path,
                detail=f"This pull request removes or renames {name}, which the other pull request uses.",
                evidence=(name,),
            )
        )
    for name in sorted(other_removed_or_renamed & current_names):
        facts.append(
            ConflictFact(
                kind="semantic",
                path=path,
                detail=f"The other pull request removes or renames {name}, which this pull request uses.",
                evidence=(name,),
            )
        )
    return facts


def merge_file_conflict(base: str, left: str, right: str) -> bool | None:
    """Three-way merge of one file. True when the merge has a textual conflict."""
    if left == right:
        return False
    try:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            base_path = root / "base"
            left_path = root / "left"
            right_path = root / "right"
            base_path.write_text(base or "", encoding="utf-8")
            left_path.write_text(left or "", encoding="utf-8")
            right_path.write_text(right or "", encoding="utf-8")
            result = subprocess.run(
                ["git", "merge-file", "-p", str(left_path), str(base_path), str(right_path)],
                check=False,
                capture_output=True,
                text=True,
            )
    except OSError:
        return None
    if result.returncode < 0 or result.returncode == 255:
        return None
    return result.returncode > 0


def merge_tree_conflicts(repo: str, base: str, left: str, right: str) -> bool | None:
    """Run git merge-tree when a local repository is available.

    Returns True on conflict, False on a clean merge, and None when git
    cannot run the check. ``base`` is the merge base when the two sides do
    not share the commits' automatic merge base.
    """
    command = ["git", "-C", repo, "merge-tree", "--write-tree"]
    if base:
        command.extend(["--merge-base", base])
    command.extend([left, right])
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if result.returncode not in {0, 1}:
        return None
    text = (result.stdout or "") + (result.stderr or "")
    if "CONFLICT" in text or result.returncode == 1:
        return True
    return False


def _changed_lines(patch: str) -> list[str]:
    lines: list[str] = []
    for line in (patch or "").splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            lines.append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            lines.append(line[1:])
    return lines


_DEF = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)")
_CLASS = re.compile(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)")


def _edited_symbols(patch: str) -> set[str]:
    """Functions whose own lines changed, including body edits inside a hunk.

    A hunk header may name the function above an insertion. Lines that belong
    to a newly defined function are attributed to that function, not the header.
    """
    names: set[str] = set()
    current_function: str | None = None
    for line in (patch or "").splitlines():
        if line.startswith("@@"):
            tail = line.split("@@")[-1]
            found = _DEF.search(tail)
            current_function = found.group(1) if found else None
            continue
        if line.startswith(("+++", "---")):
            continue
        raw = line[1:] if line[:1] in "+- " else line
        function = _DEF.match(raw)
        class_def = _CLASS.match(raw)
        if function:
            current_function = function.group(1)
        elif class_def:
            current_function = None
        if not line.startswith(("+", "-")):
            continue
        if function:
            names.add(function.group(1))
        elif class_def:
            names.add(class_def.group(1))
        elif current_function and raw.strip() and raw[:1] in " \t":
            names.add(current_function)
    return names


def conflict_severity(facts: list[ConflictFact]) -> str | None:
    """Textual merge conflicts and semantic name conflicts are high.

    The same function edited by both pull requests, when the merge is clean,
    is low.
    """
    kinds = {fact.kind for fact in facts}
    if "textual" in kinds or "semantic" in kinds:
        return "high"
    if "same_symbol" in kinds:
        return "low"
    return None


def _unique(facts: list[ConflictFact]) -> list[ConflictFact]:
    seen: set[tuple[str, str, str]] = set()
    kept: list[ConflictFact] = []
    for fact in facts:
        key = (fact.kind, fact.path, fact.detail)
        if key in seen:
            continue
        seen.add(key)
        kept.append(fact)
    return kept
