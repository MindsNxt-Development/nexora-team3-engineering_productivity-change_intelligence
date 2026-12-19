# Library Management System (Baseline)

A small, pure-Python library management application used as the baseline for Nexora Scope Validation. It manages books, members, and loans with SQLite persistence and clear business-rule validation.

This repository contains only the **baseline** feature set. Advanced behaviors (borrowing limits, fines, reservations, renewals, external notifications, and similar) are intentionally out of scope and will be introduced later through separate feature branches and pull requests.

## Features

- **Books** — add, retrieve, list, search (title/author), update, and track available copies
- **Members** — register, retrieve, list, update, and validate active status
- **Loans** — borrow and return books with borrow/due dates; track active and completed loans
- **Notifications** — generate plain-text confirmation messages for borrow and return events (no external delivery)
- **Persistence** — SQLite with parameterized queries and foreign-key constraints

## Architecture

Responsibilities are kept separate:

| Module | Responsibility |
|--------|----------------|
| `app/database.py` | Connection helpers and schema initialization |
| `app/books.py` | Book catalog and available-copy tracking |
| `app/members.py` | Member registration and active-status checks |
| `app/loans.py` | Borrow/return workflow and loan records |
| `app/notifications.py` | Message generation only |

### Directory structure

```
library-manament-demo/
├── app/
│   ├── __init__.py
│   ├── __main__.py          # Optional demo entry point
│   ├── database.py
│   ├── books.py
│   ├── members.py
│   ├── loans.py
│   └── notifications.py
├── tests/
│   ├── conftest.py          # Isolated temporary DB fixtures
│   ├── test_books.py
│   ├── test_members.py
│   └── test_loans.py
├── requirements.txt
├── .gitignore
└── README.md
```

## Requirements

- Python 3.11 or newer
- `pytest` (for tests)

## Setup

From the project root (`library-manament-demo/`):

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Database initialization

The schema is created automatically when you open a connection through the helpers:

```python
from app.database import initialize_database

conn = initialize_database("library.db")
# ... use conn with books / members / loans modules ...
conn.close()
```

Tables created: `books`, `members`, `loans`.

## Running the application

A short interactive demo seeds sample data (if needed), lists the catalog, borrows a book, and returns it:

```bash
python -m app
```

This creates/uses `library.db` in the current working directory.

### Programmatic usage example

```python
from app.database import initialize_database, close_connection
from app.books import add_book
from app.members import register_member
from app.loans import borrow_book, return_book

conn = initialize_database("library.db")
try:
    book = add_book(conn, "The Hobbit", "J.R.R. Tolkien", total_copies=2)
    member = register_member(conn, "Sam Gamgee", "sam@shire.example")
    result = borrow_book(conn, book["id"], member["id"])
    print(result["notification"])
    returned = return_book(conn, result["loan"]["id"])
    print(returned["notification"])
finally:
    close_connection(conn)
```

## Running tests

Tests use isolated temporary SQLite databases (via `tmp_path`) and do not depend on execution order.

```bash
pytest
# or, with more detail:
pytest -v
```

## Business rules (baseline)

- A book must have a non-empty title and author.
- A member must have a non-empty name and a valid email address.
- Email addresses must be unique among members.
- A member must be **active** to borrow books.
- A book must have at least one available copy before borrowing.
- Borrowing decreases `available_copies` by one; returning increases it by one.
- A loan must reference an existing book and member.
- Returning a loan that is already marked returned is rejected.
- Clear domain exceptions are raised with meaningful messages (`BookNotFoundError`, `InvalidBookError`, `MemberNotFoundError`, `InvalidMemberError`, `InactiveMemberError`, `LoanNotFoundError`, `InvalidLoanError`).

## Out of scope (not in baseline)

Do not expect these behaviors in this version:

- Maximum borrowing limits
- Duplicate active-loan prevention for the same book/member
- Automatic overdue penalties or fine calculation
- Reservations / waiting lists
- Automatic loan renewal
- Email/SMS or other external notification delivery

## License

Internal baseline project for Nexora Scope Validation testing.
