"""Map a board status string onto done, in_progress, or to_do."""

from __future__ import annotations


def status_sets(done: str, in_progress: str) -> tuple[frozenset[str], frozenset[str]]:
    return _split(done), _split(in_progress)


def normalise_status(
    raw: str,
    *,
    done: frozenset[str],
    in_progress: frozenset[str],
) -> str:
    key = (raw or "").strip().casefold()
    if key in done:
        return "done"
    if key in in_progress:
        return "in_progress"
    return "to_do"


def _split(raw: str) -> frozenset[str]:
    return frozenset(part.strip().casefold() for part in (raw or "").split(",") if part.strip())
