"""Library member registration and management."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class MemberError(Exception):
    """Base exception for member-related failures."""


class MemberNotFoundError(MemberError):
    """Raised when a member ID does not exist."""


class InvalidMemberError(MemberError):
    """Raised when member data fails validation."""


class InactiveMemberError(MemberError):
    """Raised when an inactive member attempts a restricted action."""


def _row_to_member(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a database row into a plain member dictionary."""
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "active": bool(row["active"]),
    }


def _validate_member_fields(name: str, email: str) -> None:
    """Validate name and email before insert or update."""
    if not name or not str(name).strip():
        raise InvalidMemberError("Member name is required and cannot be empty.")
    if not email or not str(email).strip():
        raise InvalidMemberError("Member email is required and cannot be empty.")
    if not _EMAIL_PATTERN.match(email.strip()):
        raise InvalidMemberError(f"Invalid email address: {email!r}.")


def register_member(
    conn: sqlite3.Connection,
    name: str,
    email: str,
    *,
    active: bool = True,
) -> dict[str, Any]:
    """Register a new library member.

    Args:
        conn: Open database connection.
        name: Member's full name (required).
        email: Member's email address (required, must be unique).
        active: Whether the member can borrow books (default True).

    Returns:
        The newly registered member as a dictionary.

    Raises:
        InvalidMemberError: If name/email are invalid or email is duplicate.
    """
    _validate_member_fields(name, email)
    name = name.strip()
    email = email.strip().lower()

    try:
        cursor = conn.execute(
            "INSERT INTO members (name, email, active) VALUES (?, ?, ?)",
            (name, email, 1 if active else 0),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        raise InvalidMemberError(
            f"A member with email {email!r} already exists."
        ) from exc

    return get_member(conn, cursor.lastrowid)


def get_member(conn: sqlite3.Connection, member_id: int) -> dict[str, Any]:
    """Retrieve a member by ID.

    Args:
        conn: Open database connection.
        member_id: Primary key of the member.

    Returns:
        Member details as a dictionary.

    Raises:
        MemberNotFoundError: If no member exists with the given ID.
    """
    row = conn.execute(
        "SELECT id, name, email, active FROM members WHERE id = ?",
        (member_id,),
    ).fetchone()
    if row is None:
        raise MemberNotFoundError(
            f"Member with id {member_id} was not found."
        )
    return _row_to_member(row)


def list_members(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all members, ordered by ID.

    Args:
        conn: Open database connection.

    Returns:
        A list of member dictionaries.
    """
    rows = conn.execute(
        "SELECT id, name, email, active FROM members ORDER BY id"
    ).fetchall()
    return [_row_to_member(row) for row in rows]


def update_member(
    conn: sqlite3.Connection,
    member_id: int,
    *,
    name: str | None = None,
    email: str | None = None,
    active: bool | None = None,
) -> dict[str, Any]:
    """Update member information. Only provided fields are changed.

    Args:
        conn: Open database connection.
        member_id: Member to update.
        name: New name, if changing.
        email: New email, if changing.
        active: New active status, if changing.

    Returns:
        The updated member dictionary.

    Raises:
        MemberNotFoundError: If the member does not exist.
        InvalidMemberError: If updated values are invalid or email conflicts.
    """
    member = get_member(conn, member_id)

    new_name = name.strip() if name is not None else member["name"]
    new_email = (
        email.strip().lower() if email is not None else member["email"]
    )
    new_active = active if active is not None else member["active"]

    _validate_member_fields(new_name, new_email)

    try:
        conn.execute(
            "UPDATE members SET name = ?, email = ?, active = ? WHERE id = ?",
            (new_name, new_email, 1 if new_active else 0, member_id),
        )
        conn.commit()
    except sqlite3.IntegrityError as exc:
        raise InvalidMemberError(
            f"A member with email {new_email!r} already exists."
        ) from exc

    return get_member(conn, member_id)


def validate_member_active(
    conn: sqlite3.Connection,
    member_id: int,
) -> dict[str, Any]:
    """Confirm that a member exists and is active.

    Args:
        conn: Open database connection.
        member_id: Member to validate.

    Returns:
        The member dictionary if valid and active.

    Raises:
        MemberNotFoundError: If the member does not exist.
        InactiveMemberError: If the member exists but is inactive.
    """
    member = get_member(conn, member_id)
    if not member["active"]:
        raise InactiveMemberError(
            f"Member id {member_id} is inactive and cannot borrow books."
        )
    return member
