"""Application settings loaded from environment variables / api/.env."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_API_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime settings. Secrets must come from the environment — never hardcode."""

    model_config = SettingsConfigDict(
        env_file=_API_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Nexora Team 3 – Engineering Productivity"
    app_env: str = "development"
    api_prefix: str = "/api/v1"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    github_api_base_url: str = "https://api.github.com"
    github_api_timeout_seconds: float = 30.0
    # Bounded retries for transient network / GitHub 5xx failures only.
    github_api_transient_retries: int = Field(default=2, ge=0, le=3)
    github_api_retry_backoff_seconds: float = Field(default=0.05, ge=0.0)

    # Fernet key for local encrypted credential storage (generate with Fernet.generate_key()).
    credentials_encryption_key: str = Field(
        default="",
        description="Url-safe base64-encoded Fernet key. Required for connect/storage.",
    )
    credentials_file_path: str = Field(
        default=str(_API_ROOT / "data" / "github_connection.enc"),
        description="Path to the encrypted local GitHub credential file.",
    )

    # Module 2 Phase 1 — live analytics request bounds (no persistence / workers).
    analytics_max_open_prs: int = Field(default=30, ge=1, le=100)
    analytics_max_closed_prs: int = Field(default=30, ge=1, le=100)
    analytics_max_closed_pages: int = Field(default=2, ge=1, le=5)
    analytics_max_detail_fetches: int = Field(default=30, ge=1, le=100)
    analytics_max_review_fetches: int = Field(default=30, ge=1, le=100)
    analytics_reviews_per_page: int = Field(default=100, ge=1, le=100)
    # Module 2 Phase 2a — bounded GitHub timeline enrichment.
    analytics_max_timeline_prs: int = Field(default=30, ge=0, le=100)
    analytics_max_timeline_pages: int = Field(default=2, ge=1, le=5)

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def credentials_path(self) -> Path:
        return Path(self.credentials_file_path).expanduser().resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
