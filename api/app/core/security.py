"""Secure credential helpers for GitHub PAT (never expose to clients)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GitHubCredentials:
    """Server-side GitHub credentials. Do not serialise into API responses."""

    token: str
    organisation: str
    account_login: str | None = None


def mask_token(token: str) -> str:
    """Return a non-reversible display mask for logs (never the raw PAT)."""
    if not token:
        return ""
    if len(token) <= 8:
        return "****"
    return f"{token[:4]}…{token[-4:]}"


def redact_secrets(text: str, *secrets: str) -> str:
    """Remove known secret values from a log/error string."""
    redacted = text
    for secret in secrets:
        value = (secret or "").strip()
        if value:
            redacted = redacted.replace(value, "[REDACTED]")
    return redacted
