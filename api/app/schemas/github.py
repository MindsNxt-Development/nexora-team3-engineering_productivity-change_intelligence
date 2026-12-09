"""Schemas for GitHub organisation connection endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class GitHubConnectRequest(BaseModel):
    """Connect using a fine-grained PAT.

    Organisation login is optional and only accepted when selecting from
    previously discovered eligible organisations (never typed freely by the user).

    When a connection already exists, this request **adds** another PAT rather
    than replacing existing connections.
    """

    personal_access_token: str = Field(min_length=1, max_length=255)
    organisation: str | None = Field(
        default=None,
        max_length=255,
        description="Selected organisation login when multiple eligible orgs exist.",
    )

    @field_validator("personal_access_token")
    @classmethod
    def normalise_token(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Personal access token is required.")
        return cleaned

    @field_validator("organisation")
    @classmethod
    def normalise_organisation(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class GitHubValidateRequest(BaseModel):
    personal_access_token: str | None = Field(default=None, max_length=255)
    organisation: str | None = Field(default=None, max_length=255)
    connection_id: str | None = Field(
        default=None,
        max_length=64,
        description="Validate a stored connection by id when no PAT is supplied.",
    )

    @field_validator("organisation")
    @classmethod
    def normalise_organisation(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("personal_access_token")
    @classmethod
    def normalise_token(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("connection_id")
    @classmethod
    def normalise_connection_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class OrganisationOption(BaseModel):
    login: str
    name: str | None = None
    role: str | None = None
    # Additive: "organisation" (default) or "user" for personal-account owners.
    owner_type: str = "organisation"


class GitHubConnectionSummary(BaseModel):
    """Public connection metadata. Never includes the raw PAT."""

    connection_id: str
    organisation: str | None = None
    organisation_name: str | None = None
    account_login: str | None = None
    membership_verified: bool = False
    last_validated_at: str | None = None
    status: str = "connected"
    # Additive: "organisation" (default) or "user".
    owner_type: str = "organisation"


class GitHubStatusResponse(BaseModel):
    connected: bool
    connection_status: str
    organisation: str | None = None
    organisation_name: str | None = None
    account_login: str | None = None
    membership_verified: bool = False
    last_validated_at: str | None = None
    message: str | None = None
    eligible_organisations: list[OrganisationOption] = Field(default_factory=list)
    connections: list[GitHubConnectionSummary] = Field(default_factory=list)
    connection_id: str | None = None
    owner_type: str | None = None


class GitHubConnectionsResponse(BaseModel):
    connected: bool
    connection_count: int = 0
    connections: list[GitHubConnectionSummary] = Field(default_factory=list)
    message: str | None = None


class GitHubValidationResponse(BaseModel):
    valid: bool
    organisation: str | None = None
    organisation_name: str | None = None
    account_login: str | None = None
    membership_verified: bool = False
    message: str
    eligible_organisations: list[OrganisationOption] = Field(default_factory=list)
    selection_required: bool = False
    connection_id: str | None = None
    status: str | None = None
    owner_type: str | None = None
