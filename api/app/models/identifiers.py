from __future__ import annotations

import uuid


def require_uuid(value: uuid.UUID | str | None) -> uuid.UUID | None:
    """Accept a UUID value and reject other text before insert."""
    if value is None or isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))
