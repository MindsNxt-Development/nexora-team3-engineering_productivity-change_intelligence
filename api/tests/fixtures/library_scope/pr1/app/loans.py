"""Borrowing and returning of library books."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from app.books import BookNotFoundError, adjust_available_copies, get_book
from app.members import get_member, validate_member_active
from app.notifications import borrow_notification, return_notification

DEFAULT_LOAN_DAYS = 14
MAX_ACTIVE_LOANS_PER_MEMBER = 3


class LoanError(Exception):
    """Base exception for loan-related failures."""


class LoanNotFoundError(LoanError):
    """Raised when a loan ID does not exist."""


class InvalidLoanError(LoanError):
    """Raised when a loan operation is not allowed."""


def _row_to_loan(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a database row into a plain loan dictionary."""
    return {
        "id": row["id"],
        "book_id": row["book_id"],
        "member_id": row["member_id"],
        "borrowed_at": row["borrowed_at"],
        "due_date": row["due_date"],
        "returned_at": row["returned_at"],
        "status": row["status"],
    }


def _count_active_loans(conn: sqlite3.Connection, member_id: int) -> int:
    """Return how many active loans a member currently holds."""
    row = conn.execute(
        "SELECT COUNT(*) AS count FROM loans "
        "WHERE member_id = ? AND status = 'active'",
        (member_id,),
    ).fetchone()
    return int(row["count"])


def get_loan(conn: sqlite3.Connection, loan_id: int) -> dict[str, Any]:
    """Retrieve a loan by ID.

    Args:
        conn: Open database connection.
        loan_id: Primary key of the loan.

    Returns:
        Loan details as a dictionary.

    Raises:
        LoanNotFoundError: If no loan exists with the given ID.
    """
    row = conn.execute(
        """
        SELECT id, book_id, member_id, borrowed_at, due_date,
               returned_at, status
        FROM loans WHERE id = ?
        """,
        (loan_id,),
    ).fetchone()
    if row is None:
        raise LoanNotFoundError(f"Loan with id {loan_id} was not found.")
    return _row_to_loan(row)


def list_loans(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List loans, optionally filtered by status.

    Args:
        conn: Open database connection.
        status: If provided, only return loans with this status
            (``'active'`` or ``'returned'``).

    Returns:
        A list of loan dictionaries ordered by ID.

    Raises:
        InvalidLoanError: If ``status`` is not a recognized value.
    """
    if status is not None and status not in ("active", "returned"):
        raise InvalidLoanError(
            "status must be 'active', 'returned', or omitted."
        )

    if status is None:
        rows = conn.execute(
            """
            SELECT id, book_id, member_id, borrowed_at, due_date,
                   returned_at, status
            FROM loans ORDER BY id
            """
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT id, book_id, member_id, borrowed_at, due_date,
                   returned_at, status
            FROM loans WHERE status = ? ORDER BY id
            """,
            (status,),
        ).fetchall()

    return [_row_to_loan(row) for row in rows]


def borrow_book(
    conn: sqlite3.Connection,
    book_id: int,
    member_id: int,
    *,
    loan_days: int = DEFAULT_LOAN_DAYS,
    borrowed_on: date | None = None,
) -> dict[str, Any]:
    """Borrow an available book for an active member.

    Reduces available copies by one, creates an active loan, and returns
    the loan record together with a generated notification message.

    Enforces a maximum of ``MAX_ACTIVE_LOANS_PER_MEMBER`` active loans
    per member. Returning a loan frees capacity for a later borrow.

    Args:
        conn: Open database connection.
        book_id: Book to borrow.
        member_id: Member borrowing the book.
        loan_days: Number of days until the due date (default 14).
        borrowed_on: Borrow date (defaults to today).

    Returns:
        A dictionary with keys ``loan``, ``book``, ``member``, and
        ``notification``.

    Raises:
        BookNotFoundError: If the book does not exist.
        MemberNotFoundError: If the member does not exist.
        InactiveMemberError: If the member is inactive.
        InvalidLoanError: If no copies are available, the member is at the
            active-loan limit, or loan_days is invalid.
    """
    if not isinstance(loan_days, int) or isinstance(loan_days, bool) or loan_days < 1:
        raise InvalidLoanError("loan_days must be a positive integer.")

    member = validate_member_active(conn, member_id)
    book = get_book(conn, book_id)

    active_count = _count_active_loans(conn, member_id)
    if active_count >= MAX_ACTIVE_LOANS_PER_MEMBER:
        raise InvalidLoanError(
            f"Member id {member_id} already has {active_count} active "
            f"loans (maximum {MAX_ACTIVE_LOANS_PER_MEMBER})."
        )

    if book["available_copies"] < 1:
        raise InvalidLoanError(
            f"Book id {book_id} ('{book['title']}') has no available copies."
        )

    borrow_date = borrowed_on or date.today()
    due = borrow_date + timedelta(days=loan_days)

    try:
        adjust_available_copies(conn, book_id, -1, commit=False)
        cursor = conn.execute(
            """
            INSERT INTO loans (
                book_id, member_id, borrowed_at, due_date,
                returned_at, status
            )
            VALUES (?, ?, ?, ?, NULL, 'active')
            """,
            (
                book_id,
                member_id,
                borrow_date.isoformat(),
                due.isoformat(),
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    loan = get_loan(conn, cursor.lastrowid)
    book = get_book(conn, book_id)
    message = borrow_notification(loan, book, member)

    return {
        "loan": loan,
        "book": book,
        "member": member,
        "notification": message,
    }


def return_book(
    conn: sqlite3.Connection,
    loan_id: int,
    *,
    returned_on: date | None = None,
) -> dict[str, Any]:
    """Return a borrowed book, completing the loan.

    Increases available copies by one and marks the loan as returned.

    Args:
        conn: Open database connection.
        loan_id: Active loan to complete.
        returned_on: Return date (defaults to today).

    Returns:
        A dictionary with keys ``loan``, ``book``, ``member``, and
        ``notification``.

    Raises:
        LoanNotFoundError: If the loan does not exist.
        InvalidLoanError: If the loan has already been returned.
        BookNotFoundError: If the associated book no longer exists.
    """
    loan = get_loan(conn, loan_id)

    if loan["status"] == "returned":
        raise InvalidLoanError(
            f"Loan id {loan_id} has already been returned."
        )

    return_date = returned_on or date.today()

    try:
        # Ensure book still exists before adjusting stock.
        get_book(conn, loan["book_id"])
        adjust_available_copies(conn, loan["book_id"], 1, commit=False)
        conn.execute(
            """
            UPDATE loans
            SET status = 'returned', returned_at = ?
            WHERE id = ?
            """,
            (return_date.isoformat(), loan_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    loan = get_loan(conn, loan_id)
    book = get_book(conn, loan["book_id"])
    member = get_member(conn, loan["member_id"])
    message = return_notification(loan, book, member)

    return {
        "loan": loan,
        "book": book,
        "member": member,
        "notification": message,
    }


# Re-export for callers that only import from loans.
__all__ = [
    "DEFAULT_LOAN_DAYS",
    "MAX_ACTIVE_LOANS_PER_MEMBER",
    "InvalidLoanError",
    "LoanError",
    "LoanNotFoundError",
    "BookNotFoundError",
    "borrow_book",
    "get_loan",
    "list_loans",
    "return_book",
]
