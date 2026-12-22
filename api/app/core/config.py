"""Application settings loaded from environment variables / api/.env."""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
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

    # Shared OpenAI-compatible language model selection. Secrets stay on the server.
    llm_provider: str = Field(
        default="nvidia",
        description=(
            "Active chat provider: 'nvidia' (Nemotron), 'gemini', or 'openai'. "
            "Invalid values raise a configuration error; there is no silent fallback."
        ),
    )
    nvidia_api_key: str = Field(
        default="",
        description="NVIDIA API key for the OpenAI-compatible endpoint. Never log or return it.",
    )
    nvidia_model: str = "nvidia/nemotron-3-ultra-550b-a55b"
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    # Normal completions. Nemotron Ultra's default reasoning mode can run well past 30s.
    nvidia_api_timeout_seconds: float = Field(default=120.0, ge=1.0, le=600.0)
    # Connectivity probe only. Kept separate so a short health check cannot inherit the analysis budget.
    nvidia_health_timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    gemini_api_key: str = Field(
        default="",
        description=(
            "Google Gemini API key for the OpenAI-compatible Chat Completions endpoint. "
            "Never log or return it."
        ),
    )
    gemini_model: str = "gemini-2.5-flash"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    gemini_api_timeout_seconds: float = Field(default=120.0, ge=1.0, le=600.0)
    gemini_health_timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    openai_api_key: str = Field(
        default="",
        description=(
            "OpenAI API key for the Chat Completions endpoint. Never log or return it."
        ),
    )
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_timeout_seconds: float = Field(default=120.0, ge=1.0, le=600.0)
    openai_health_timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    # Bounded retry for transient provider rate limits (never quota exhaustion).
    llm_rate_limit_max_retries: int = Field(default=2, ge=0, le=5)
    llm_rate_limit_base_delay_seconds: float = Field(default=2.0, ge=0.0, le=60.0)
    llm_rate_limit_max_delay_seconds: float = Field(default=30.0, ge=0.0, le=120.0)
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
    # DORA Discovery Phase 3 — encrypted workflow configuration registry (not runs/metrics).
    workflow_registry_file_path: str = Field(
        default=str(_API_ROOT / "data" / "deployment_workflow_registry.enc"),
        description="Path to the encrypted local deployment workflow registry file.",
    )
    # Phase 1 SQLite foundation — local engineering-data database (no entity tables yet).
    database_file_path: str = Field(
        default=str(_API_ROOT / "data" / "nexora.db"),
        description="Path to the local SQLite database file (Engineering Productivity only).",
    )
    # Phase 3.1 — Change Intelligence PostgreSQL (independent from EP SQLite).
    ci_database_url: str = Field(
        default="",
        description=(
            "SQLAlchemy URL for the Change Intelligence PostgreSQL database "
            "(for example postgresql+psycopg://user:pass@host:5433/nexora_ci). "
            "Never log this value. Empty keeps the in-memory mapping-review store "
            "unless ci_mapping_store_backend explicitly requires PostgreSQL."
        ),
    )
    ci_mapping_store_backend: str = Field(
        default="auto",
        description=(
            "Mapping-review store backend: 'memory', 'postgresql', or 'auto'. "
            "'auto' selects postgresql when ci_database_url is set, otherwise memory. "
            "Production (app_env=production) requires postgresql."
        ),
    )
    ci_database_pool_size: int = Field(default=5, ge=1, le=50)
    ci_database_max_overflow: int = Field(default=10, ge=0, le=50)
    ci_database_pool_timeout_seconds: float = Field(default=30.0, ge=1.0, le=300.0)
    # Hybrid POC — data-mode switch (mock default).
    ci_data_mode: str = Field(
        default="mock",
        description=(
            "Change Intelligence data mode: 'mock' (default) or 'hybrid'. "
            "Hybrid keeps mock Team 1 / Team 2 and requires a live GitHubClient "
            "(PRs, snapshots, Checks) plus CI_HYBRID_REPOSITORY — no silent mock "
            "GitHub fallback. Invalid values raise."
        ),
    )
    ci_hybrid_repository: str = Field(
        default="",
        description=(
            "Required owner/name for the dedicated Hybrid GitHub test repository when "
            "CI_DATA_MODE=hybrid. Live discovery is limited to this allowlist."
        ),
    )
    ci_hybrid_pr_task_map: str = Field(
        default="",
        description=(
            "JSON explicit live PR → mock Team 2 task map for hybrid mode. "
            'Example: {"acme/checkout#42":"team2:task:ci-fixture"} or '
            '[{"repository":"acme/checkout","pull_request":42,"task_ids":["team2:task:ci-fixture"]}]. '
            "Empty means all live PRs are unmapped. Never inferred from titles/authors."
        ),
    )
    ci_scope_judge_model: str = Field(
        default="",
        description=(
            "Optional override for the scope and fulfilment judge model. "
            "Empty falls back to the active LLM_PROVIDER model from settings."
        ),
    )
    judge_fallback_model: str = Field(
        default="",
        validation_alias="JUDGE_FALLBACK_MODEL",
        description=(
            "Optional fallback judge model used once after a provider error. "
            "Validation errors do not trigger this fallback."
        ),
    )
    ci_scope_judge_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    ci_scope_judge_max_tokens: int = Field(default=8000, ge=256, le=128000)
    ci_scope_judge_timeout_seconds: float = Field(default=240.0, ge=1.0, le=600.0)
    ci_scope_prompt_max_chars: int = Field(default=96000, ge=1000, le=500000)
    ci_scope_chunk_max_chars: int = Field(
        default=24000,
        ge=1000,
        le=500000,
        description=(
            "Prompt budget for one attribution call. Hunks are packed by file "
            "(tests beside their implementation) under this budget so each call, "
            "and its reply, stays well below the model's limits."
        ),
    )
    ci_scope_hunk_context_lines: int = Field(default=8, ge=0, le=40)
    required_checks: str = Field(
        default="",
        description=(
            "Optional comma-separated names of required CI checks. When empty, "
            "required checks are read from the base branch's protection rules; "
            "when neither exists, every reported check is treated as required."
        ),
    )
    attribution_votes: int = Field(
        default=3,
        ge=1,
        le=7,
        validation_alias=AliasChoices("ATTRIBUTION_VOTES", "CI_SCOPE_SELF_CONSISTENCY_RUNS"),
        description=(
            "Hunk attribution judge runs per pull request; each hunk takes the "
            "majority role and criteria across runs."
        ),
    )
    fulfilment_votes: int = Field(
        default=2,
        ge=1,
        le=3,
        validation_alias=AliasChoices("FULFILMENT_VOTES"),
        description=(
            "Fulfilment judge runs started in parallel per pull request. With two, a "
            "third breaks a disagreement; a criterion without a majority label is "
            "needs_review."
        ),
    )
    ci_fulfilment_judge_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    ci_fulfilment_judge_max_tokens: int = Field(default=16000, ge=256, le=128000)
    ci_fulfilment_judge_timeout_seconds: float = Field(default=240.0, ge=1.0, le=600.0)
    ci_fulfilment_prompt_max_chars: int = Field(default=96000, ge=1000, le=500000)
    ci_model_explanations: bool = Field(
        default=False,
        description=(
            "When true, run explanation-only sidecar model calls after the "
            "deterministic pipeline. Default false."
        ),
    )
    ci_task_provider: str = Field(
        default="mock",
        description=(
            "Task source for Change Intelligence: 'mock' or 'monday'. "
            "Monday loads the configured board."
        ),
    )
    monday_api_token: str = Field(
        default="",
        description="Monday.com API token. Never log or return it.",
    )
    monday_board_id: str = Field(
        default="",
        description="Monday.com board id used when CI_TASK_PROVIDER=monday.",
    )
    monday_board_ids: str = Field(
        default="",
        description=(
            "Comma-separated Monday.com board ids. When set, every listed board "
            "is loaded. MONDAY_BOARD_ID remains the single-board fallback."
        ),
    )
    monday_api_url: str = Field(
        default="https://api.monday.com/v2",
        description="Monday.com GraphQL endpoint.",
    )
    cross_task_impact_enabled: bool = Field(
        default=True,
        validation_alias=AliasChoices("CROSS_TASK_IMPACT_ENABLED"),
        description=(
            "When true, after scope validation, assess which other board tasks "
            "the pull request affects. Does not change the scope verdict."
        ),
    )
    cross_task_votes: int = Field(
        default=1,
        ge=1,
        le=3,
        validation_alias=AliasChoices("CROSS_TASK_VOTES"),
        description="Cross-task judgement runs per pull request. Default 1.",
    )
    done_statuses: str = Field(
        default="Done,Completed,Closed",
        validation_alias=AliasChoices("DONE_STATUSES"),
        description="Comma-separated task statuses treated as done.",
    )
    in_progress_statuses: str = Field(
        default="Working on it,In Progress,In Review",
        validation_alias=AliasChoices("IN_PROGRESS_STATUSES"),
        description="Comma-separated task statuses treated as in progress.",
    )
    # Phase 2 — persist live catalogue discoveries into SQLite (write-through).
    catalogue_persist_enabled: bool = Field(
        default=True,
        description="Upsert discovered organisations/repositories after live catalogue fetch.",
    )
    # Phase 2 — optional DB-backed catalogue reconstruction (default off until parity validated).
    catalogue_read_from_database: bool = Field(
        default=False,
        description=(
            "When true, replace the live repository list with SQLite reconstruction "
            "after persistence. Live GitHub discovery still runs."
        ),
    )
    # Phase 3 — workflow registry backend. Encrypted file remains SoT until parity validated.
    workflow_registry_use_database: bool = Field(
        default=False,
        description=(
            "When true, read/write workflow registry configuration from SQLite. "
            "Default false keeps the encrypted registry as the active source of truth."
        ),
    )
    # Phase 7 — SQLite analytics reads (default off; live GitHub remains SoT).
    analytics_read_from_sqlite: bool = Field(
        default=False,
        description=(
            "Master switch for SQLite analytics reads. Default false keeps live GitHub. "
            "When true with empty allowlists, all repositories use SQLite (full cutover). "
            "When true with allowlists, only matching repositories/organisations use SQLite."
        ),
    )
    analytics_sqlite_repository_allowlist: str = Field(
        default="",
        description=(
            "Comma-separated owner/repo identities (case-insensitive) eligible for "
            "SQLite analytics when analytics_read_from_sqlite is true. Empty means "
            "no repository-level restriction (see organisation allowlist / full mode)."
        ),
    )
    analytics_sqlite_organisation_allowlist: str = Field(
        default="",
        description=(
            "Comma-separated organisation logins (case-insensitive). When the master "
            "flag is true, repositories owned by these organisations use SQLite. "
            "Empty means no organisation-level restriction."
        ),
    )
    analytics_sqlite_max_staleness_hours: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Optional readiness gate: SyncEntityStatus.last_success_at older than this "
            "many hours fails the freshness check. None means no staleness policy is "
            "enforced (operators must apply an agreed threshold). Proposed default for "
            "review: 72 hours."
        ),
    )
    analytics_sqlite_parity_compare: bool = Field(
        default=False,
        description=(
            "Reserved dual-run comparison flag. Currently unused — Phase 7.7 parity "
            "harness is the supported comparison mechanism. Default false."
        ),
    )
    # Phase 4 — workflow-run synchronisation bounds (manual trigger only).
    sync_workflow_runs_initial_days: int = Field(default=180, ge=1, le=730)
    sync_workflow_runs_overlap_days: int = Field(default=2, ge=0, le=30)
    sync_workflow_runs_max_pages_per_workflow: int = Field(default=50, ge=1, le=200)
    sync_workflow_runs_per_page: int = Field(default=100, ge=1, le=100)
    # Phase 5 — pull-request graph synchronisation bounds (manual trigger only).
    sync_pull_requests_initial_days: int = Field(default=180, ge=1, le=730)
    sync_pull_requests_overlap_days: int = Field(default=2, ge=0, le=30)
    sync_pull_requests_max_pages: int = Field(default=50, ge=1, le=200)
    sync_pull_requests_per_page: int = Field(default=100, ge=1, le=100)
    sync_pull_request_reviews_max_pages: int = Field(default=20, ge=1, le=100)
    sync_pull_request_files_max_pages: int = Field(default=20, ge=1, le=100)
    sync_pull_request_timeline_max_pages: int = Field(default=20, ge=1, le=100)
    sync_pull_request_child_per_page: int = Field(default=100, ge=1, le=100)
    # Phase 6 — lead-time commit snapshot synchronisation (manual trigger only).
    # Independent from live metrics_max_compares_per_request / metrics_max_commit_pr_lookups.
    sync_lead_time_commits_initial_days: int = Field(default=180, ge=1, le=730)
    sync_lead_time_commits_overlap_days: int = Field(default=2, ge=0, le=30)
    sync_lead_time_max_compares_per_repo: int = Field(default=100, ge=1, le=500)
    sync_lead_time_max_commit_pr_lookups: int = Field(default=50, ge=0, le=250)
    sync_lead_time_commit_pr_per_page: int = Field(default=5, ge=1, le=30)
    sync_lead_time_workflow_runs_max_pages: int = Field(default=50, ge=1, le=200)
    sync_lead_time_workflow_runs_per_page: int = Field(default=100, ge=1, le=100)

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

    # Module 3 Phase 3a — bounded GitHub Actions deployment history.
    deployments_max_pages_per_workflow: int = Field(default=3, ge=1, le=10)
    deployments_github_per_page: int = Field(default=50, ge=1, le=100)

    # DORA Discovery Phase 2 — read-only workflow classification bounds.
    discovery_max_workflow_pages: int = Field(default=3, ge=1, le=10)
    discovery_workflows_per_page: int = Field(default=50, ge=1, le=100)
    discovery_max_yaml_fetches_per_repo: int = Field(default=20, ge=1, le=100)
    discovery_max_repositories: int = Field(default=50, ge=1, le=200)
    discovery_repo_concurrency: int = Field(default=2, ge=1, le=3)

    # Module 3 Phase 3b — DORA Deployment Frequency / Lead Time bounds.
    metrics_baseline_lookback_days: int = Field(default=90, ge=1, le=365)
    metrics_max_compares_per_request: int = Field(default=20, ge=1, le=50)
    metrics_max_supporting_commits: int = Field(default=50, ge=1, le=250)
    metrics_max_commit_pr_lookups: int = Field(default=10, ge=0, le=50)
    # Module 3 Phase 3c — recovery matching may need successes after ``to``.
    metrics_recovery_lookahead_days: int = Field(default=90, ge=0, le=365)

    # Module 3 Phase 3d — Code Churn & File Revisit bounds.
    metrics_revisit_window_days: int = Field(default=30, ge=1, le=180)
    metrics_churn_max_closed_pages: int = Field(default=5, ge=1, le=10)
    metrics_churn_closed_per_page: int = Field(default=50, ge=1, le=100)
    metrics_churn_max_prs: int = Field(default=50, ge=1, le=100)
    metrics_churn_max_detail_fetches: int = Field(default=50, ge=1, le=100)
    # Must be >= metrics_churn_max_prs so in-window PRs kept for churn are also
    # eligible for file enrichment; a lower default systematically marked File
    # Revisit incomplete whenever the in-window sample exceeded this cap.
    metrics_revisit_max_file_prs: int = Field(default=50, ge=1, le=100)
    metrics_revisit_max_file_pages_per_pr: int = Field(default=2, ge=1, le=5)
    metrics_files_per_page: int = Field(default=100, ge=1, le=100)

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def credentials_path(self) -> Path:
        return Path(self.credentials_file_path).expanduser().resolve()

    @property
    def workflow_registry_path(self) -> Path:
        return Path(self.workflow_registry_file_path).expanduser().resolve()

    @property
    def database_path(self) -> Path:
        return Path(self.database_file_path).expanduser().resolve()

    @property
    def database_url(self) -> str:
        # Absolute path so Alembic and the app share the same SQLite file.
        return f"sqlite:///{self.database_path}"

    @property
    def resolved_ci_mapping_store_backend(self) -> str:
        """Return 'memory' or 'postgresql' after applying auto/production rules."""
        raw = (self.ci_mapping_store_backend or "auto").strip().lower()
        if raw not in {"memory", "postgresql", "auto"}:
            raise ValueError(
                "CI_MAPPING_STORE_BACKEND must be one of: memory, postgresql, auto."
            )
        if self.app_env.strip().lower() == "production":
            if raw == "memory":
                raise ValueError(
                    "In-memory CI mapping store is not allowed when APP_ENV=production."
                )
            if raw == "auto":
                raw = "postgresql"
            if not self.ci_database_url.strip():
                raise ValueError(
                    "CI_DATABASE_URL is required when APP_ENV=production "
                    "(Change Intelligence PostgreSQL)."
                )
            return "postgresql"
        if raw == "auto":
            return "postgresql" if self.ci_database_url.strip() else "memory"
        if raw == "postgresql" and not self.ci_database_url.strip():
            raise ValueError(
                "CI_DATABASE_URL is required when CI_MAPPING_STORE_BACKEND=postgresql."
            )
        return raw

    @property
    def resolved_ci_data_mode(self) -> str:
        """Return 'mock' or 'hybrid' after normalizing CI_DATA_MODE."""
        raw = (self.ci_data_mode or "mock").strip().lower()
        if raw not in {"mock", "hybrid"}:
            raise ValueError("CI_DATA_MODE must be one of: mock, hybrid.")
        return raw


@lru_cache
def get_settings() -> Settings:
    return Settings()
