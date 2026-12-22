"""No-LLM replay of cached scope cases.

Each case stores the cached judge attributions, fulfilment labels, and
cross-task findings. The test re-runs the deterministic scope steps and
fails when the verdict, hunk roles, fulfilment labels, or cross-task
findings differ from ``expectations.json``.
"""

from __future__ import annotations

import pytest

from tests.unit.change_intelligence.scope_replay import (
    load_expectations,
    load_inputs,
    replay_case,
)

_CASES = load_inputs()
_EXPECTED = load_expectations()


def test_replay_expectations_cover_every_cached_case() -> None:
    assert {case["id"] for case in _CASES} == set(_EXPECTED)
    assert {case["id"] for case in _CASES} == {
        "library-A1T",
        "library-A2T",
        "library-A3",
        "library-A4",
        "library-B2",
        "leave-1",
        "leave-2",
        "leave-3",
        "leave-4",
        "leave-5",
        "leave-6",
        "leave-7",
        "ticketing-1",
        "ticketing-2",
        "ticketing-3",
        "ticketing-4",
        "ticketing-5",
    }


@pytest.mark.parametrize("case", _CASES, ids=[case["id"] for case in _CASES])
def test_cached_scope_replay_matches_expectations(case: dict) -> None:
    expected = _EXPECTED[case["id"]]
    actual = replay_case(case)
    assert actual["scope_verdict"] == expected["scope_verdict"]
    assert actual["hunk_roles"] == expected["hunk_roles"]
    assert actual["fulfilment_labels"] == expected["fulfilment_labels"]
    assert actual["cross_task_findings"] == expected["cross_task_findings"]
