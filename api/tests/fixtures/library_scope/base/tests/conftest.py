"""Shared pytest fixtures providing isolated temporary databases."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.database import initialize_database


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Return a unique temporary database file path for each test."""
    return tmp_path / "test_library.db"


@pytest.fixture
def conn(db_path: Path) -> sqlite3.Connection:
    """Provide an initialized SQLite connection that is closed after the test."""
    connection = initialize_database(db_path)
    yield connection
    connection.close()
