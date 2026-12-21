"""Simple in-process notification message generators.

These helpers produce human-readable messages for borrow and return events.
They do not send email, SMS, or call any external service.
"""

from __future__ import annotations

from typing import Any


def borrow_notification(loan: dict[str, Any], book: dict[str, Any], member: dict[str, Any]) -> str:
    """Generate a notification message for a successful borrow event.

    Args:
        loan: Loan record dictionary.
        book: Book record dictionary.
        member: Member record dictionary.

    Returns:
        A plain-text notification message.
    """
    return (
        f"Borrow confirmation: {member['name']} ({member['email']}) "
        f"borrowed '{book['title']}' by {book['author']}. "
        f"Loan id {loan['id']}; due on {loan['due_date']}."
    )


def return_notification(loan: dict[str, Any], book: dict[str, Any], member: dict[str, Any]) -> str:
    """Generate a notification message for a successful return event.

    Args:
        loan: Loan record dictionary.
        book: Book record dictionary.
        member: Member record dictionary.

    Returns:
        A plain-text notification message.
    """
    return (
        f"Return confirmation: {member['name']} ({member['email']}) "
        f"returned '{book['title']}' by {book['author']}. "
        f"Loan id {loan['id']}; returned on {loan['returned_at']}."
    )


def welcome_notification(member: dict[str, Any]) -> str:
    """Generate a welcome message for a newly registered member.

    Args:
        member: Member record dictionary.

    Returns:
        A plain-text welcome message.
    """
    return (
        f"Welcome to the library, {member['name']}! "
        f"Your member id is {member['id']}. "
        f"We will contact you at {member['email']}."
    )
