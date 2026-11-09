"""Pagination helpers for GitHub list endpoints."""

from __future__ import annotations

import re
from typing import Any

_MAX_PER_PAGE = 100
_DEFAULT_PER_PAGE = 30
_NEXT_REL_RE = re.compile(r'rel\s*=\s*["\']?next["\']?', re.IGNORECASE)


def normalize_page(page: int) -> int:
    """Ensure page is at least 1."""
    return max(int(page), 1)


def clamp_per_page(
    per_page: int,
    *,
    default: int = _DEFAULT_PER_PAGE,
    maximum: int = _MAX_PER_PAGE,
) -> int:
    """Clamp per_page into the GitHub-safe range [1, maximum]."""
    value = int(per_page)
    if value < 1:
        return default
    return min(value, maximum)


def github_list_params(
    *,
    page: int = 1,
    per_page: int = _DEFAULT_PER_PAGE,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build query params for a single GitHub list page (never fetches all pages)."""
    params: dict[str, Any] = {
        "page": normalize_page(page),
        "per_page": clamp_per_page(per_page),
    }
    if extra:
        params.update({k: v for k, v in extra.items() if v is not None})
    return params


def has_next_page(link_header: str | None) -> bool:
    """Parse GitHub Link header for a rel=next entry (quoted or unquoted)."""
    if not link_header:
        return False
    return bool(_NEXT_REL_RE.search(link_header))
