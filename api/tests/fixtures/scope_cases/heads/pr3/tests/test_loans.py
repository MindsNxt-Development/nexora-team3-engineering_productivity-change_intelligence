"""Tests for borrowing, returning, and loan integrity rules."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.books import BookNotFoundError, add_book, get_book
from app.database import get_connection, initialize_database
from app.loans import (
    MEMBER_ACTIVE_LOAN_LIMIT,
    InvalidLoanError,
    LoanNotFoundError,
    borrow_book,
    get_loan,
    list_loans,
    return_book,
)
from app.members import InactiveMemberError, MemberNotFoundError, register_member


def _seed_book_and_member(
    conn: sqlite3.Connection,
    *,
    copies: int = 2,
    active: bool = True,
) -> tuple[dict, dict]:
    book = add_book(conn, "Dune", "Frank Herbert", total_copies=copies)
    member = register_member(
        conn, "Reader One", "reader@example.com", active=active
    )
    return book, member


def test_successful_borrow_and_return(conn: sqlite3.Connection) -> None:
    book, member = _seed_book_and_member(conn, copies=2)

    borrow_result = borrow_book(conn, book["id"], member["id"], loan_days=7)
    loan = borrow_result["loan"]

    assert loan["status"] == "active"
    assert loan["book_id"] == book["id"]
    assert loan["member_id"] == member["id"]
    assert loan["returned_at"] is None
    assert loan["borrowed_at"] == date.today().isoformat()
    assert loan["due_date"] == (date.today() + timedelta(days=7)).isoformat()
    assert "Borrow confirmation" in borrow_result["notification"]

    after_borrow = get_book(conn, book["id"])
    assert after_borrow["available_copies"] == 1

    return_result = return_book(conn, loan["id"])
    returned = return_result["loan"]

    assert returned["status"] == "returned"
    assert returned["returned_at"] == date.today().isoformat()
    assert "Return confirmation" in return_result["notification"]

    after_return = get_book(conn, book["id"])
    assert after_return["available_copies"] == 2


def test_borrow_unavailable_book(conn: sqlite3.Connection) -> None:
    book, member = _seed_book_and_member(conn, copies=1)
    borrow_book(conn, book["id"], member["id"])

    other = register_member(conn, "Other", "other@example.com")
    with pytest.raises(InvalidLoanError, match="no available copies"):
        borrow_book(conn, book["id"], other["id"])

    # Stock must remain at zero after the failed attempt.
    assert get_book(conn, book["id"])["available_copies"] == 0


def test_borrow_with_inactive_member(conn: sqlite3.Connection) -> None:
    book, member = _seed_book_and_member(conn, copies=1, active=False)

    with pytest.raises(InactiveMemberError, match="inactive"):
        borrow_book(conn, book["id"], member["id"])

    assert get_book(conn, book["id"])["available_copies"] == 1


def test_borrow_nonexistent_book(conn: sqlite3.Connection) -> None:
    member = register_member(conn, "Reader", "r@example.com")

    with pytest.raises(BookNotFoundError):
        borrow_book(conn, 999, member["id"])


def test_borrow_nonexistent_member(conn: sqlite3.Connection) -> None:
    book = add_book(conn, "Title", "Author", total_copies=1)

    with pytest.raises(MemberNotFoundError):
        borrow_book(conn, book["id"], 999)


def test_return_already_returned_loan(conn: sqlite3.Connection) -> None:
    book, member = _seed_book_and_member(conn, copies=1)
    result = borrow_book(conn, book["id"], member["id"])
    loan_id = result["loan"]["id"]

    return_book(conn, loan_id)

    with pytest.raises(InvalidLoanError, match="already been returned"):
        return_book(conn, loan_id)

    assert get_book(conn, book["id"])["available_copies"] == 1


def test_return_unknown_loan(conn: sqlite3.Connection) -> None:
    with pytest.raises(LoanNotFoundError, match="999"):
        return_book(conn, 999)


def test_list_active_and_completed_loans(conn: sqlite3.Connection) -> None:
    book, member = _seed_book_and_member(conn, copies=3)
    first = borrow_book(conn, book["id"], member["id"])["loan"]
    second = borrow_book(conn, book["id"], member["id"])["loan"]
    return_book(conn, first["id"])

    active = list_loans(conn, status="active")
    returned = list_loans(conn, status="returned")
    all_loans = list_loans(conn)

    assert len(active) == 1
    assert active[0]["id"] == second["id"]
    assert len(returned) == 1
    assert returned[0]["id"] == first["id"]
    assert len(all_loans) == 2


def test_loan_persistence_and_copy_integrity(db_path: Path) -> None:
    """Loans and copy counts survive reconnecting to the database."""
    conn = initialize_database(db_path)
    book = add_book(conn, "Persisted", "Author", total_copies=2)
    member = register_member(conn, "Pat", "pat@example.com")
    loan_id = borrow_book(conn, book["id"], member["id"])["loan"]["id"]
    conn.close()

    reopened = get_connection(db_path)
    try:
        loan = get_loan(reopened, loan_id)
        assert loan["status"] == "active"
        assert get_book(reopened, book["id"])["available_copies"] == 1

        return_book(reopened, loan_id)
        assert get_book(reopened, book["id"])["available_copies"] == 2
        assert get_loan(reopened, loan_id)["status"] == "returned"
    finally:
        reopened.close()


def _seed_books(conn: sqlite3.Connection, count: int) -> list[dict]:
    return [
        add_book(conn, f"Book {index}", "Author", total_copies=1)
        for index in range(count)
    ]


def test_member_can_hold_up_to_the_loan_limit(conn: sqlite3.Connection) -> None:
    member = register_member(conn, "Limit Reader", "limit@example.com")
    books = _seed_books(conn, MEMBER_ACTIVE_LOAN_LIMIT)

    for book in books:
        borrow_book(conn, book["id"], member["id"])

    assert len(list_loans(conn, status="active")) == MEMBER_ACTIVE_LOAN_LIMIT


def test_borrow_beyond_the_loan_limit_is_rejected(conn: sqlite3.Connection) -> None:
    member = register_member(conn, "Limit Reader", "limit@example.com")
    books = _seed_books(conn, MEMBER_ACTIVE_LOAN_LIMIT + 1)

    for book in books[:MEMBER_ACTIVE_LOAN_LIMIT]:
        borrow_book(conn, book["id"], member["id"])

    extra = books[MEMBER_ACTIVE_LOAN_LIMIT]
    with pytest.raises(InvalidLoanError, match="limit"):
        borrow_book(conn, extra["id"], member["id"])

    assert get_book(conn, extra["id"])["available_copies"] == 1


def test_returning_a_book_restores_borrowing_capacity(conn: sqlite3.Connection) -> None:
    member = register_member(conn, "Limit Reader", "limit@example.com")
    books = _seed_books(conn, MEMBER_ACTIVE_LOAN_LIMIT + 1)

    loans = [
        borrow_book(conn, book["id"], member["id"])["loan"]
        for book in books[:MEMBER_ACTIVE_LOAN_LIMIT]
    ]
    return_book(conn, loans[0]["id"])

    result = borrow_book(conn, books[MEMBER_ACTIVE_LOAN_LIMIT]["id"], member["id"])
    assert result["loan"]["status"] == "active"
