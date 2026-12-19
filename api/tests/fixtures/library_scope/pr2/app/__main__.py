"""Simple interactive demo for the Library Management System.

Run with::

    python -m app
"""

from __future__ import annotations

from app.books import add_book, list_books, search_books
from app.database import close_connection, initialize_database
from app.loans import borrow_book, list_loans, return_book
from app.members import list_members, register_member


def run_demo() -> None:
    """Initialize the database and walk through a short borrow/return demo."""
    conn = initialize_database("library.db")
    try:
        print("Library Management System (baseline)")
        print("Database: library.db\n")

        if not list_books(conn):
            print("Seeding sample data...")
            book = add_book(
                conn, "The Hobbit", "J.R.R. Tolkien", total_copies=2
            )
            member = register_member(
                conn, "Samwise Gamgee", "sam@shire.example"
            )
            print(f"  Added book id={book['id']}: {book['title']}")
            print(f"  Registered member id={member['id']}: {member['name']}")
        else:
            book = list_books(conn)[0]
            members = list_members(conn)
            if not members:
                member = register_member(
                    conn, "Samwise Gamgee", "sam@shire.example"
                )
            else:
                member = members[0]
            print(f"Using book id={book['id']}: {book['title']}")
            print(f"Using member id={member['id']}: {member['name']}")

        print("\nCatalog:")
        for item in list_books(conn):
            print(
                f"  [{item['id']}] {item['title']} by {item['author']} "
                f"({item['available_copies']}/{item['total_copies']} available)"
            )

        matches = search_books(conn, title="hobbit")
        print(f"\nSearch title='hobbit': {len(matches)} result(s)")

        active = list_loans(conn, status="active")
        if not active and book["available_copies"] > 0:
            result = borrow_book(conn, book["id"], member["id"])
            print(f"\n{result['notification']}")
            loan_id = result["loan"]["id"]
        elif active:
            loan_id = active[0]["id"]
            print(f"\nExisting active loan id={loan_id}")
        else:
            print("\nNo available copies to borrow.")
            return

        returned = return_book(conn, loan_id)
        print(returned["notification"])

        print("\nActive loans:", len(list_loans(conn, status="active")))
        print("Returned loans:", len(list_loans(conn, status="returned")))
    finally:
        close_connection(conn)


if __name__ == "__main__":
    run_demo()
