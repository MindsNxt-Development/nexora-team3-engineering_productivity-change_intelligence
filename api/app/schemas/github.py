"""Schemas for GitHub organisation connection endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class GitHubConnectRequest(BaseModel):
    """Connect using a fine-grained PAT.

    Organisation login is optional and only accepted when selecting from
    previously discovered eligible organisations (never typed freely by the user).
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


class OrganisationOption(BaseModel):
    login: str
    name: str | None = None
    role: str | None = None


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


class GitHubValidationResponse(BaseModel):
    valid: bool
    organisation: str | None = None
    organisation_name: str | None = None
    account_login: str | None = None
    membership_verified: bool = False
    message: str
    eligible_organisations: list[OrganisationOption] = Field(default_factory=list)
    selection_required: bool = False
