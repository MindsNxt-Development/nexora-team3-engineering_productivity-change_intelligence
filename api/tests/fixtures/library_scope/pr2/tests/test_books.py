"""Tests for book catalog operations and persistence."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.books import (
    BookNotFoundError,
    InvalidBookError,
    add_book,
    get_book,
    list_books,
    search_books,
    search_books_by_query,
    update_book,
)
from app.database import get_connection, initialize_database


def test_add_and_get_book(conn: sqlite3.Connection) -> None:
    book = add_book(conn, "The Hobbit", "J.R.R. Tolkien", total_copies=3)

    assert book["id"] is not None
    assert book["title"] == "The Hobbit"
    assert book["author"] == "J.R.R. Tolkien"
    assert book["total_copies"] == 3
    assert book["available_copies"] == 3

    fetched = get_book(conn, book["id"])
    assert fetched == book


def test_add_book_requires_title_and_author(conn: sqlite3.Connection) -> None:
    with pytest.raises(InvalidBookError, match="title"):
        add_book(conn, "", "Author", total_copies=1)

    with pytest.raises(InvalidBookError, match="author"):
        add_book(conn, "Title", "  ", total_copies=1)


def test_add_book_rejects_negative_copies(conn: sqlite3.Connection) -> None:
    with pytest.raises(InvalidBookError, match="total_copies"):
        add_book(conn, "Title", "Author", total_copies=-1)


def test_list_books(conn: sqlite3.Connection) -> None:
    add_book(conn, "Book A", "Author A", total_copies=1)
    add_book(conn, "Book B", "Author B", total_copies=2)

    books = list_books(conn)
    assert len(books) == 2
    assert books[0]["title"] == "Book A"
    assert books[1]["title"] == "Book B"


def test_search_books_by_title_and_author(conn: sqlite3.Connection) -> None:
    add_book(conn, "Clean Code", "Robert Martin", total_copies=1)
    add_book(conn, "Clean Architecture", "Robert Martin", total_copies=1)
    add_book(conn, "The Pragmatic Programmer", "Andy Hunt", total_copies=1)

    by_title = search_books(conn, title="clean")
    assert len(by_title) == 2
    assert {b["title"] for b in by_title} == {
        "Clean Code",
        "Clean Architecture",
    }

    by_author = search_books(conn, author="hunt")
    assert len(by_author) == 1
    assert by_author[0]["title"] == "The Pragmatic Programmer"

    by_both = search_books(conn, title="clean", author="martin")
    assert len(by_both) == 2


def test_search_requires_a_term(conn: sqlite3.Connection) -> None:
    with pytest.raises(InvalidBookError, match="title or author"):
        search_books(conn)


def test_search_by_query_matches_title(conn: sqlite3.Connection) -> None:
    add_book(conn, "The Hobbit", "J.R.R. Tolkien", total_copies=1)
    add_book(conn, "Dune", "Frank Herbert", total_copies=1)

    matches = search_books_by_query(conn, "hobbit")
    assert len(matches) == 1
    assert matches[0]["title"] == "The Hobbit"


def test_search_by_query_matches_author(conn: sqlite3.Connection) -> None:
    add_book(conn, "The Hobbit", "J.R.R. Tolkien", total_copies=1)
    add_book(conn, "Dune", "Frank Herbert", total_copies=1)

    matches = search_books_by_query(conn, "herbert")
    assert len(matches) == 1
    assert matches[0]["author"] == "Frank Herbert"


def test_search_by_query_is_case_insensitive(conn: sqlite3.Connection) -> None:
    add_book(conn, "Clean Code", "Robert Martin", total_copies=1)

    by_title = search_books_by_query(conn, "CLEAN")
    by_author = search_books_by_query(conn, "martin")

    assert len(by_title) == 1
    assert by_title[0]["title"] == "Clean Code"
    assert len(by_author) == 1
    assert by_author[0]["author"] == "Robert Martin"


def test_search_by_query_returns_no_results(conn: sqlite3.Connection) -> None:
    add_book(conn, "Dune", "Frank Herbert", total_copies=1)

    matches = search_books_by_query(conn, "unrelated-term")
    assert matches == []


def test_search_by_query_rejects_blank_query(conn: sqlite3.Connection) -> None:
    with pytest.raises(InvalidBookError, match="query"):
        search_books_by_query(conn, "   ")


def test_get_book_not_found(conn: sqlite3.Connection) -> None:
    with pytest.raises(BookNotFoundError, match="999"):
        get_book(conn, 999)


def test_update_book_details(conn: sqlite3.Connection) -> None:
    book = add_book(conn, "Old Title", "Old Author", total_copies=2)

    updated = update_book(
        conn,
        book["id"],
        title="New Title",
        author="New Author",
        total_copies=5,
    )

    assert updated["title"] == "New Title"
    assert updated["author"] == "New Author"
    assert updated["total_copies"] == 5
    assert updated["available_copies"] == 5


def test_update_book_tracks_available_copies(conn: sqlite3.Connection) -> None:
    book = add_book(conn, "Title", "Author", total_copies=3)
    # Simulate one copy already on loan by manually lowering available.
    conn.execute(
        "UPDATE books SET available_copies = 2 WHERE id = ?",
        (book["id"],),
    )
    conn.commit()

    updated = update_book(conn, book["id"], total_copies=4)
    assert updated["total_copies"] == 4
    assert updated["available_copies"] == 3


def test_database_persistence(db_path: Path) -> None:
    """Data written through one connection is readable after reopen."""
    conn = initialize_database(db_path)
    book = add_book(conn, "Persisted Book", "Persisted Author", total_copies=2)
    book_id = book["id"]
    conn.close()

    reopened = get_connection(db_path)
    try:
        fetched = get_book(reopened, book_id)
        assert fetched["title"] == "Persisted Book"
        assert fetched["author"] == "Persisted Author"
        assert fetched["total_copies"] == 2
        assert fetched["available_copies"] == 2
    finally:
        reopened.close()
