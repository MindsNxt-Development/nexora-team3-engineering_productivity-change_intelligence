"""Same-repository checks for build and deployment links.

These run when the ORM writes a row. A raw SQL insert does not run them.
The database foreign keys still require the referenced row to exist.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.engine import Connection

from app.core.database import Base


def _as_uuid(value: uuid.UUID | str | None) -> uuid.UUID | None:
    if value is None or isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def repository_id_of(
    connection: Connection, table_name: str, pk_name: str, pk_value: uuid.UUID
) -> uuid.UUID | None:
    table = Base.metadata.tables[table_name]
    row = connection.execute(
        select(table.c.repository_id).where(table.c[pk_name] == pk_value)
    ).first()
    if row is None:
        return None
    return _as_uuid(row[0])


def require_same_repository(
    connection: Connection,
    expected_repository_id: uuid.UUID,
    table_name: str,
    pk_name: str,
    pk_value: uuid.UUID | None,
    label: str,
) -> None:
    if pk_value is None:
        return
    found = repository_id_of(connection, table_name, pk_name, pk_value)
    if found is not None and found != _as_uuid(expected_repository_id):
        raise ValueError(f"{label} must belong to the same repository")
