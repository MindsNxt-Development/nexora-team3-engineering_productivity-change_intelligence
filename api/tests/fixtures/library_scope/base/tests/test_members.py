"""Tests for member registration, updates, and validation."""

from __future__ import annotations

import sqlite3

import pytest

from app.members import (
    InactiveMemberError,
    InvalidMemberError,
    MemberNotFoundError,
    get_member,
    list_members,
    register_member,
    update_member,
    validate_member_active,
)


def test_register_and_get_member(conn: sqlite3.Connection) -> None:
    member = register_member(conn, "Ada Lovelace", "ada@example.com")

    assert member["id"] is not None
    assert member["name"] == "Ada Lovelace"
    assert member["email"] == "ada@example.com"
    assert member["active"] is True

    fetched = get_member(conn, member["id"])
    assert fetched == member


def test_register_member_requires_name_and_email(
    conn: sqlite3.Connection,
) -> None:
    with pytest.raises(InvalidMemberError, match="name"):
        register_member(conn, "", "valid@example.com")

    with pytest.raises(InvalidMemberError, match="email"):
        register_member(conn, "Name", "")

    with pytest.raises(InvalidMemberError, match="Invalid email"):
        register_member(conn, "Name", "not-an-email")


def test_register_duplicate_email_rejected(conn: sqlite3.Connection) -> None:
    register_member(conn, "First", "same@example.com")

    with pytest.raises(InvalidMemberError, match="already exists"):
        register_member(conn, "Second", "same@example.com")


def test_list_members(conn: sqlite3.Connection) -> None:
    register_member(conn, "Alice", "alice@example.com")
    register_member(conn, "Bob", "bob@example.com")

    members = list_members(conn)
    assert len(members) == 2
    assert members[0]["name"] == "Alice"
    assert members[1]["name"] == "Bob"


def test_update_member_information(conn: sqlite3.Connection) -> None:
    member = register_member(conn, "Old Name", "old@example.com")

    updated = update_member(
        conn,
        member["id"],
        name="New Name",
        email="new@example.com",
        active=False,
    )

    assert updated["name"] == "New Name"
    assert updated["email"] == "new@example.com"
    assert updated["active"] is False


def test_get_member_not_found(conn: sqlite3.Connection) -> None:
    with pytest.raises(MemberNotFoundError, match="999"):
        get_member(conn, 999)


def test_validate_member_active_success(conn: sqlite3.Connection) -> None:
    member = register_member(conn, "Active User", "active@example.com")
    validated = validate_member_active(conn, member["id"])
    assert validated["id"] == member["id"]
    assert validated["active"] is True


def test_validate_inactive_member(conn: sqlite3.Connection) -> None:
    member = register_member(
        conn, "Inactive User", "inactive@example.com", active=False
    )

    with pytest.raises(InactiveMemberError, match="inactive"):
        validate_member_active(conn, member["id"])


def test_validate_missing_member(conn: sqlite3.Connection) -> None:
    with pytest.raises(MemberNotFoundError):
        validate_member_active(conn, 42)
