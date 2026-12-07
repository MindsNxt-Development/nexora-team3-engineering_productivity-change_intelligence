"""Alembic environment for Change Intelligence PostgreSQL migrations."""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Ensure `api/` is on sys.path when Alembic is launched from the persistence package.
_API_ROOT = Path(__file__).resolve().parents[4]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.change_intelligence.persistence.base import CIBase  # noqa: E402
from app.change_intelligence.persistence import models as _ci_models  # noqa: E402, F401
from app.change_intelligence.persistence.db import redact_database_url  # noqa: E402
from app.core.config import get_settings  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = CIBase.metadata


def get_url() -> str:
    settings = get_settings()
    url = settings.ci_database_url.strip()
    if not url:
        raise RuntimeError(
            "CI_DATABASE_URL is required to run Change Intelligence migrations. "
            f"(refusing to use EP SQLite URL)"
        )
    if not url.startswith("postgresql"):
        raise RuntimeError(
            "CI migrations require a PostgreSQL CI_DATABASE_URL, "
            f"got {redact_database_url(url)!r}."
        )
    return url


def run_migrations_offline() -> None:
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        future=True,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
