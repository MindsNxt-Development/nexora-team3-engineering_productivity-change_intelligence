"""Unit tests for pagination helpers (Phase 5)."""

from app.utils.pagination import (
    clamp_per_page,
    github_list_params,
    has_next_page,
    normalize_page,
)


def test_normalize_page() -> None:
    assert normalize_page(1) == 1
    assert normalize_page(0) == 1
    assert normalize_page(-3) == 1
    assert normalize_page(12) == 12


def test_clamp_per_page() -> None:
    assert clamp_per_page(0) == 30
    assert clamp_per_page(-1) == 30
    assert clamp_per_page(50) == 50
    assert clamp_per_page(100) == 100
    assert clamp_per_page(500) == 100


def test_github_list_params() -> None:
    params = github_list_params(page=2, per_page=10, extra={"state": "open", "sha": None})
    assert params == {"page": 2, "per_page": 10, "state": "open"}

    clamped = github_list_params(page=0, per_page=250, extra={"type": "all"})
    assert clamped["page"] == 1
    assert clamped["per_page"] == 100
    assert clamped["type"] == "all"


def test_has_next_page() -> None:
    assert has_next_page('<https://api.github.com/resource?page=2>; rel="next"') is True
    assert has_next_page("<https://api.github.com/resource?page=2>; rel='next'") is True
    assert has_next_page("<https://api.github.com/resource?page=2>; rel=next") is True
    assert (
        has_next_page(
            '<https://api.github.com/resource?page=1>; rel="prev", '
            '<https://api.github.com/resource?page=3>; rel="next"'
        )
        is True
    )
    assert has_next_page('<https://api.github.com/resource?page=1>; rel="prev"') is False
    assert has_next_page(None) is False
    assert has_next_page("") is False
