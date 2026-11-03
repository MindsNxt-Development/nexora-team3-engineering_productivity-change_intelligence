from __future__ import annotations

from datetime import datetime


def require_aware_datetime(value: datetime) -> datetime:
    """Reject a provider timestamp that has no UTC offset.

    Bookkeeping columns are not passed through this function.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("provider timestamp requires a timezone offset")
    return value
