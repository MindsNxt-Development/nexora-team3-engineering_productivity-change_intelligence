"""Bounded baseline-candidate selection independent of PR changed files.

Uses the already available path inventory. Filename overlap is a ranking
signal only: nearby source files remain eligible when names do not contain
requirement keywords. This module does not fetch contents or classify
fulfilment.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from app.change_intelligence.analysis.repository_intelligence import classify_file_role
from app.change_intelligence.analysis.requirement_evidence_windowing import retrieval_terms
from app.change_intelligence.schemas.repository_intelligence import RepositoryFileRole

# Additional Contents fetches beyond the PR-contribution snapshot.
MAX_BASELINE_CANDIDATE_FILES = 12


@dataclass(frozen=True)
class BaselineCandidateSelection:
    """Inventory-ranked baseline paths chosen for a bounded content fetch."""

    selected_paths: list[str]
    eligible_paths: list[str]
    budget: int
    budget_exhausted: bool
    notes: list[str]


def select_baseline_candidate_paths(
    *,
    inventory_paths: list[str],
    already_selected: list[str],
    requirement_statements: list[str],
    changed_paths: list[str] | None = None,
    max_files: int = MAX_BASELINE_CANDIDATE_FILES,
) -> BaselineCandidateSelection:
    """Rank uninspected source files for a separate baseline retrieval pass."""
    budget = max(0, int(max_files))
    selected = {
        path.replace("\\", "/").lstrip("./")
        for path in already_selected
        if path
    }
    changed = [
        path.replace("\\", "/").lstrip("./")
        for path in (changed_paths or [])
        if path
    ]
    terms: set[str] = set()
    for statement in requirement_statements:
        terms |= retrieval_terms(statement or "")

    eligible: list[str] = []
    for raw in inventory_paths:
        path = (raw or "").replace("\\", "/").lstrip("./")
        if not path or path in selected:
            continue
        if classify_file_role(path) != RepositoryFileRole.SOURCE:
            continue
        eligible.append(path)
    eligible = list(dict.fromkeys(eligible))

    ranked = sorted(
        eligible,
        key=lambda path: (
            -_baseline_candidate_score(path, terms=terms, changed_paths=changed),
            path,
        ),
    )
    chosen = ranked[:budget]
    exhausted = len(ranked) > len(chosen)
    notes: list[str] = []
    if chosen:
        notes.append(
            f"Selected {len(chosen)} additional baseline candidate file(s) "
            f"within a fetch budget of {budget}."
        )
    if exhausted:
        notes.append(
            "Baseline candidate fetch budget was exhausted; remaining inventory "
            "paths were listed but not inspected."
        )
    elif not eligible:
        notes.append(
            "No additional baseline candidate source files remained after the "
            "PR-contribution snapshot."
        )
    return BaselineCandidateSelection(
        selected_paths=chosen,
        eligible_paths=eligible,
        budget=budget,
        budget_exhausted=exhausted,
        notes=notes,
    )


def baseline_candidate_inspection_complete(
    *,
    inventory_paths: list[str] | None,
    inspected_paths: set[str],
    changed_paths: list[str] | None = None,
) -> bool:
    """True only when every eligible baseline source file has inspected content.

    An inventory listing alone never counts as inspection.
    """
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
        # No separate baseline modules exist; inspection of baseline candidates
        # is vacuously complete only when the inventory itself was available.
        return True
    return all(path in inspected for path in eligible)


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


def _baseline_candidate_score(
    path: str,
    *,
    terms: set[str],
    changed_paths: list[str],
) -> int:
    """Rank candidates without requiring requirement keywords in the filename."""
    score = 1
    path_terms = retrieval_terms(path.replace("/", " ").replace(".", " "))
    score += 10 * len(path_terms & terms)
    candidate = PurePosixPath(path)
    candidate_dir = str(candidate.parent)
    candidate_root = candidate.parts[0] if candidate.parts else ""
    for changed in changed_paths:
        changed_path = PurePosixPath(changed)
        if candidate_dir and candidate_dir == str(changed_path.parent):
            score += 6
            break
    for changed in changed_paths:
        changed_path = PurePosixPath(changed)
        changed_root = changed_path.parts[0] if changed_path.parts else ""
        if candidate_root and candidate_root == changed_root:
            score += 4
            break
    return score
