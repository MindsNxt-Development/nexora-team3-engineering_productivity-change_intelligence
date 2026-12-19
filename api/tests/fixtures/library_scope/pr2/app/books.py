"""Book catalog operations for the library management system."""

from __future__ import annotations

import sqlite3
from typing import Any


class BookError(Exception):
    """Base exception for book-related failures."""


class BookNotFoundError(BookError):
    """Raised when a book ID does not exist."""


class InvalidBookError(BookError):
    """Raised when book data fails validation."""


def _row_to_book(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a database row into a plain book dictionary."""
    return {
        "id": row["id"],
        "title": row["title"],
        "author": row["author"],
        "total_copies": row["total_copies"],
        "available_copies": row["available_copies"],
    }


def _validate_book_fields(
    title: str,
    author: str,
    total_copies: int,
    available_copies: int | None = None,
) -> None:
    """Validate core book fields before insert or update."""
    if not title or not str(title).strip():
        raise InvalidBookError("Book title is required and cannot be empty.")
    if not author or not str(author).strip():
        raise InvalidBookError("Book author is required and cannot be empty.")
    if not isinstance(total_copies, int) or isinstance(total_copies, bool):
        raise InvalidBookError("total_copies must be an integer.")
    if total_copies < 0:
        raise InvalidBookError("total_copies cannot be negative.")
    if available_copies is not None:
        if not isinstance(available_copies, int) or isinstance(available_copies, bool):
            raise InvalidBookError("available_copies must be an integer.")
        if available_copies < 0:
            raise InvalidBookError("available_copies cannot be negative.")
        if available_copies > total_copies:
            raise InvalidBookError(
                "available_copies cannot exceed total_copies."
            )


def add_book(
    conn: sqlite3.Connection,
    title: str,
    author: str,
    total_copies: int = 1,
) -> dict[str, Any]:
    """Add a new book to the catalog.

    Available copies are initialized to ``total_copies``.

    Args:
        conn: Open database connection.
        title: Book title (required).
        author: Book author (required).
        total_copies: Number of physical copies (default 1).

    Returns:
        The newly created book as a dictionary.

    Raises:
        InvalidBookError: If title, author, or copy counts are invalid.
    """
    _validate_book_fields(title, author, total_copies)
    title = title.strip()
    author = author.strip()

    cursor = conn.execute(
        """
        INSERT INTO books (title, author, total_copies, available_copies)
        VALUES (?, ?, ?, ?)
        """,
        (title, author, total_copies, total_copies),
    )
    conn.commit()
    book_id = cursor.lastrowid
    return get_book(conn, book_id)


def get_book(conn: sqlite3.Connection, book_id: int) -> dict[str, Any]:
    """Retrieve a book by its ID.

    Args:
        conn: Open database connection.
        book_id: Primary key of the book.

    Returns:
        Book details as a dictionary.

    Raises:
        BookNotFoundError: If no book exists with the given ID.
    """
    row = conn.execute(
        "SELECT id, title, author, total_copies, available_copies "
        "FROM books WHERE id = ?",
        (book_id,),
    ).fetchone()
    if row is None:
        raise BookNotFoundError(f"Book with id {book_id} was not found.")
    return _row_to_book(row)


def list_books(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all books in the catalog, ordered by ID.

    Args:
        conn: Open database connection.

    Returns:
        A list of book dictionaries.
    """
    rows = conn.execute(
        "SELECT id, title, author, total_copies, available_copies "
        "FROM books ORDER BY id"
    ).fetchall()
    return [_row_to_book(row) for row in rows]


def search_books(
    conn: sqlite3.Connection,
    *,
    title: str | None = None,
    author: str | None = None,
) -> list[dict[str, Any]]:
    """Search books by title and/or author (case-insensitive substring match).

    At least one of ``title`` or ``author`` must be provided.

    Args:
        conn: Open database connection.
        title: Optional title search fragment.
        author: Optional author search fragment.

    Returns:
        Matching books ordered by ID.

    Raises:
        InvalidBookError: If neither search term is provided.
    """
    if not title and not author:
        raise InvalidBookError(
            "Provide at least a title or author search term."
        )

    clauses: list[str] = []
    params: list[str] = []

    if title:
        clauses.append("LOWER(title) LIKE LOWER(?)")
        params.append(f"%{title.strip()}%")
    if author:
        clauses.append("LOWER(author) LIKE LOWER(?)")
        params.append(f"%{author.strip()}%")

    where = " AND ".join(clauses)
    rows = conn.execute(
        f"SELECT id, title, author, total_copies, available_copies "
        f"FROM books WHERE {where} ORDER BY id",
        params,
    ).fetchall()
    return [_row_to_book(row) for row in rows]


def search_books_by_query(
    conn: sqlite3.Connection,
    query: str,
) -> list[dict[str, Any]]:
    """Search books by title or author using a single query string.

    Matching is case-insensitive and supports partial matches. A book is
    returned when the query appears in its title or its author.

    Args:
        conn: Open database connection.
        query: Search fragment to match against title or author.

    Returns:
        Matching books ordered by ID. An empty list if nothing matches.

    Raises:
        InvalidBookError: If ``query`` is missing or blank.
    """
    if not query or not str(query).strip():
        raise InvalidBookError("A search query is required.")

    pattern = f"%{query.strip()}%"
    rows = conn.execute(
        """
        SELECT id, title, author, total_copies, available_copies
        FROM books
        WHERE LOWER(title) LIKE LOWER(?)
           OR LOWER(author) LIKE LOWER(?)
        ORDER BY id
        """,
        (pattern, pattern),
    ).fetchall()
    return [_row_to_book(row) for row in rows]


def update_book(
    conn: sqlite3.Connection,
    book_id: int,
    *,
    title: str | None = None,
    author: str | None = None,
    total_copies: int | None = None,
) -> dict[str, Any]:
    """Update book details. Only provided fields are changed.

    When ``total_copies`` changes, ``available_copies`` is adjusted by the
    same delta so loaned copies remain consistent. The resulting available
    count is never allowed to go below zero.

    Args:
        conn: Open database connection.
        book_id: Book to update.
        title: New title, if changing.
        author: New author, if changing.
        total_copies: New total copy count, if changing.

    Returns:
        The updated book dictionary.

    Raises:
        BookNotFoundError: If the book does not exist.
        InvalidBookError: If updated values are invalid.
    """
    book = get_book(conn, book_id)

    new_title = title.strip() if title is not None else book["title"]
    new_author = author.strip() if author is not None else book["author"]
    new_total = total_copies if total_copies is not None else book["total_copies"]

    if total_copies is not None:
        delta = new_total - book["total_copies"]
        new_available = book["available_copies"] + delta
        if new_available < 0:
            raise InvalidBookError(
                "Cannot reduce total_copies below the number of copies "
                "currently on loan."
            )
    else:
        new_available = book["available_copies"]

    _validate_book_fields(new_title, new_author, new_total, new_available)

    conn.execute(
        """
        UPDATE books
        SET title = ?, author = ?, total_copies = ?, available_copies = ?
        WHERE id = ?
        """,
        (new_title, new_author, new_total, new_available, book_id),
    )
    conn.commit()
    return get_book(conn, book_id)


def adjust_available_copies(
    conn: sqlite3.Connection,
    book_id: int,
    delta: int,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Change available copies by ``delta`` (positive or negative).

    Intended for use by the loans module when borrowing or returning.

    Args:
        conn: Open database connection.
        book_id: Book whose stock changes.
        delta: Amount to add (or subtract if negative).
        commit: Whether to commit immediately (default True).

    Returns:
        Updated book dictionary.

    Raises:
        BookNotFoundError: If the book does not exist.
        InvalidBookError: If the adjustment would go out of valid range.
    """
    book = get_book(conn, book_id)
    new_available = book["available_copies"] + delta
    if new_available < 0:
        raise InvalidBookError(
            f"Book id {book_id} has no available copies."
        )
    if new_available > book["total_copies"]:
        raise InvalidBookError(
            f"available_copies for book id {book_id} cannot exceed "
            f"total_copies ({book['total_copies']})."
        )

    conn.execute(
        "UPDATE books SET available_copies = ? WHERE id = ?",
        (new_available, book_id),
    )
    if commit:
        conn.commit()
    return get_book(conn, book_id)
