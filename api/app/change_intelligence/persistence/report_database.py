"""Connection-target guards for the Module 12 PostgreSQL test database.

The developer database ``nexora_ci`` is never a legal target for Module 12
test setup, migration, or teardown.
"""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import text
from sqlalchemy.engine import Connection

DEVELOPER_CI_DATABASE = "nexora_ci"
MODULE12_TEST_DATABASE = "nexora_ci_m12_test"
MAINTENANCE_DATABASE = "postgres"


class Module12DatabaseTargetError(RuntimeError):
    """Raised before any create, migrate, or drop against the wrong database."""


def database_name_from_url(url: str) -> str:
    return urlsplit(url).path.lstrip("/").split("?", 1)[0]


def url_for_database(url: str, database: str) -> str:
    if database == DEVELOPER_CI_DATABASE:
        raise Module12DatabaseTargetError(
            "Refusing to build a Module 12 test URL for the developer nexora_ci database."
        )
    if database not in {MODULE12_TEST_DATABASE, MAINTENANCE_DATABASE}:
        raise Module12DatabaseTargetError(
            f"Refusing Module 12 test URL for unexpected database {database!r}."
        )
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, ""))


def assert_safe_module12_target(url: str) -> str:
    """Return the database name only when the URL points at the test database."""
    name = database_name_from_url(url)
    if name == DEVELOPER_CI_DATABASE:
        raise Module12DatabaseTargetError(
            "Refusing to create, migrate, or drop the developer nexora_ci database."
        )
    if name != MODULE12_TEST_DATABASE:
        raise Module12DatabaseTargetError(
            "Refusing Module 12 PostgreSQL operation against "
            f"{name!r}. The only allowed database is {MODULE12_TEST_DATABASE!r}."
        )
    return name


def assert_maintenance_database(current: str) -> str:
    """Accept only the maintenance database ``postgres``."""
    if current == DEVELOPER_CI_DATABASE:
        raise Module12DatabaseTargetError(
            "Refusing Module 12 maintenance operation on the developer nexora_ci database."
        )
    if current != MAINTENANCE_DATABASE:
        raise Module12DatabaseTargetError(
            "Refusing Module 12 maintenance operation on "
            f"{current!r}. Expected {MAINTENANCE_DATABASE!r}."
        )
    return current


def refuse_existing_test_database(*, connected_database: str, exists: bool) -> None:
    """Stop before create when the test database is already present."""
    assert_maintenance_database(connected_database)
    if exists:
        raise Module12DatabaseTargetError(
            "nexora_ci_m12_test already exists. Refusing to create, reuse, "
            "migrate, modify, or drop it."
        )


def assert_may_drop_owned_test_database(
    *,
    connected_database: str,
    database_name: str,
    owned: bool,
) -> None:
    """Allow DROP only for a database this run created, from ``postgres``."""
    assert_maintenance_database(connected_database)
    if database_name == DEVELOPER_CI_DATABASE or database_name != MODULE12_TEST_DATABASE:
        raise Module12DatabaseTargetError(
            f"Refusing to drop unexpected database {database_name!r}."
        )
    if not owned:
        raise Module12DatabaseTargetError(
            "Refusing to drop nexora_ci_m12_test because this run did not create it."
        )


def assert_current_database(connection: Connection, expected: str) -> str:
    if expected == DEVELOPER_CI_DATABASE:
        raise Module12DatabaseTargetError(
            "Refusing to verify a connection to the developer nexora_ci database."
        )
    current = connection.execute(text("SELECT current_database()")).scalar_one()
    if current == DEVELOPER_CI_DATABASE:
        raise Module12DatabaseTargetError(
            "Refusing Module 12 operation because the connection is nexora_ci."
        )
    if current != expected:
        raise Module12DatabaseTargetError(
            f"Refusing Module 12 operation: connected to {current!r}, expected {expected!r}."
        )
    return str(current)
