"""Module 12 PostgreSQL tests.

The test creates ``nexora_ci_m12_test`` only when that database is absent.
It never drops a database it did not create, and it never connects to
``nexora_ci``.
"""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.change_intelligence.core.errors import ChangeIntelligenceConflictError
from app.change_intelligence.persistence.models import CIAnalysisReportSnapshotRow
from app.change_intelligence.persistence.postgres_analysis_report_store import (
    PostgresAnalysisReportStore,
)
from app.change_intelligence.persistence.report_database import (
    DEVELOPER_CI_DATABASE,
    MAINTENANCE_DATABASE,
    MODULE12_TEST_DATABASE,
    Module12DatabaseTargetError,
    assert_current_database,
    assert_maintenance_database,
    assert_may_drop_owned_test_database,
    assert_safe_module12_target,
    refuse_existing_test_database,
    url_for_database,
)
from app.change_intelligence.schemas.analysis_report import AnalysisReportRequest
from app.change_intelligence.services.analysis_report import AnalysisReportService

API_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = (
    API_ROOT / "app" / "change_intelligence" / "persistence" / "alembic.ini"
)
ALEMBIC = API_ROOT / ".venv" / "bin" / "alembic"
BASE = "d" * 40
HEAD = "e" * 40


def _credential_url() -> str:
    return os.environ.get(
        "CI_DATABASE_URL",
        "postgresql+psycopg://nexora_ci:nexora_ci_dev@127.0.0.1:5433/nexora_ci",
    )


def _maintenance_url() -> str:
    return url_for_database(_credential_url(), MAINTENANCE_DATABASE)


def _postgres_available(url: str) -> bool:
    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as connection:
            assert_current_database(connection, MAINTENANCE_DATABASE)
            connection.execute(text("SELECT 1"))
        engine.dispose()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not ALEMBIC.is_file() or not _postgres_available(_maintenance_url()),
    reason=(
        "Module 12 PostgreSQL tests need api/.venv alembic and a PostgreSQL "
        "server reachable through the CI credentials. The developer nexora_ci "
        "database is not used."
    ),
)


def _admin_engine():
    engine = create_engine(
        _maintenance_url(), isolation_level="AUTOCOMMIT", pool_pre_ping=True
    )
    with engine.connect() as connection:
        current = assert_current_database(connection, MAINTENANCE_DATABASE)
        assert_maintenance_database(current)
    return engine


def _database_exists(admin) -> bool:
    with admin.connect() as connection:
        current = assert_current_database(connection, MAINTENANCE_DATABASE)
        assert_maintenance_database(current)
        found = connection.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": MODULE12_TEST_DATABASE},
        ).scalar()
    return found == 1


def _create_owned_database(admin) -> tuple[str, bool]:
    with admin.connect() as connection:
        current = assert_current_database(connection, MAINTENANCE_DATABASE)
        assert_maintenance_database(current)
    refuse_existing_test_database(
        connected_database=MAINTENANCE_DATABASE,
        exists=_database_exists(admin),
    )
    owned = False
    with admin.connect() as connection:
        assert_current_database(connection, MAINTENANCE_DATABASE)
        connection.execute(text(f'CREATE DATABASE "{MODULE12_TEST_DATABASE}"'))
        owned = True
    test_url = url_for_database(_credential_url(), MODULE12_TEST_DATABASE)
    assert_safe_module12_target(test_url)
    if test_url.endswith(f"/{DEVELOPER_CI_DATABASE}"):
        raise Module12DatabaseTargetError("Refusing to use nexora_ci as the test target.")
    probe = create_engine(test_url, pool_pre_ping=True)
    try:
        with probe.connect() as connection:
            assert_current_database(connection, MODULE12_TEST_DATABASE)
    finally:
        probe.dispose()
    return test_url, owned


def _drop_owned_database(admin, owned: bool) -> None:
    with admin.connect() as connection:
        current = assert_current_database(connection, MAINTENANCE_DATABASE)
        assert_may_drop_owned_test_database(
            connected_database=str(current),
            database_name=MODULE12_TEST_DATABASE,
            owned=owned,
        )
        connection.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :name AND pid <> pg_backend_pid()"
            ),
            {"name": MODULE12_TEST_DATABASE},
        )
        connection.execute(text(f'DROP DATABASE IF EXISTS "{MODULE12_TEST_DATABASE}"'))


def _alembic(test_url: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    assert_safe_module12_target(test_url)
    probe = create_engine(test_url, pool_pre_ping=True)
    try:
        with probe.connect() as connection:
            assert_current_database(connection, MODULE12_TEST_DATABASE)
    finally:
        probe.dispose()
    env = os.environ.copy()
    env["CI_DATABASE_URL"] = test_url
    return subprocess.run(
        [str(ALEMBIC), "-c", str(ALEMBIC_INI), *arguments],
        cwd=str(API_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _request(generated_at: datetime) -> AnalysisReportRequest:
    return AnalysisReportRequest(
        repository_id="repo-m12",
        pull_request_id="pr-m12",
        pull_request_number=12,
        base_revision=BASE,
        head_revision=HEAD,
        task_id="task-m12",
        generated_at=generated_at,
    )


def test_failed_migration_drops_only_the_database_this_run_created() -> None:
    admin = _admin_engine()
    owned = False
    try:
        test_url, owned = _create_owned_database(admin)
        failed = _alembic(test_url, "upgrade", "not_a_module12_revision")
        assert failed.returncode != 0
    finally:
        if owned:
            _drop_owned_database(admin, owned)
        admin.dispose()
    if owned:
        check = _admin_engine()
        try:
            assert _database_exists(check) is False
        finally:
            check.dispose()


def test_migration_immutability_and_isolated_downgrade() -> None:
    admin = _admin_engine()
    test_engine = None
    owned = False
    test_url = ""
    try:
        test_url, owned = _create_owned_database(admin)
        probe = create_engine(test_url, pool_pre_ping=True)
        try:
            with probe.connect() as connection:
                assert_current_database(connection, MODULE12_TEST_DATABASE)
        finally:
            probe.dispose()
        upgrade = _alembic(test_url, "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stdout + upgrade.stderr

        test_engine = create_engine(test_url, pool_pre_ping=True)
        with test_engine.connect() as connection:
            assert_current_database(connection, MODULE12_TEST_DATABASE)
        tables = set(inspect(test_engine).get_table_names())
        assert "ci_analysis_report_snapshots" in tables
        assert "ci_mapping_reviews" in tables

        with test_engine.connect() as connection:
            trigger = connection.execute(
                text(
                    "SELECT 1 FROM pg_trigger WHERE tgname = 'ci_m12_snapshots_immutable'"
                )
            ).scalar()
            function = connection.execute(
                text(
                    "SELECT 1 FROM pg_proc WHERE proname = 'ci_m12_reject_snapshot_mutation'"
                )
            ).scalar()
        assert trigger == 1
        assert function == 1

        factory = sessionmaker(bind=test_engine, expire_on_commit=False, class_=Session)
        service = AnalysisReportService(PostgresAnalysisReportStore(factory))
        first = service.record(_request(datetime(2026, 3, 5, 1, 0, tzinfo=UTC)))
        second = service.record(_request(datetime(2026, 3, 6, 1, 0, tzinfo=UTC)))
        assert second.snapshot_id == first.snapshot_id
        assert second.generated_at == first.generated_at
        assert first.completeness == "unavailable"

        with factory() as session:
            row = session.get(CIAnalysisReportSnapshotRow, first.snapshot_id)
            assert row is not None
            row.readiness_status = "changed"
            with pytest.raises(ChangeIntelligenceConflictError) as immutable:
                session.commit()
            assert immutable.value.code == "ci_report_snapshot_immutable"
            session.rollback()

        with pytest.raises(DBAPIError):
            with test_engine.begin() as connection:
                assert_current_database(connection, MODULE12_TEST_DATABASE)
                connection.execute(
                    text(
                        "UPDATE ci_analysis_report_snapshots "
                        "SET readiness_status = 'changed'"
                    )
                )
        with pytest.raises(DBAPIError):
            with test_engine.begin() as connection:
                assert_current_database(connection, MODULE12_TEST_DATABASE)
                connection.execute(text("DELETE FROM ci_analysis_report_snapshots"))

        with test_engine.connect() as connection:
            remaining = connection.execute(
                text("SELECT count(*) FROM ci_analysis_report_snapshots")
            ).scalar_one()
        assert remaining == 1
        test_engine.dispose()
        test_engine = None

        downgrade = _alembic(test_url, "downgrade", "-1")
        assert downgrade.returncode == 0, downgrade.stdout + downgrade.stderr
        test_engine = create_engine(test_url, pool_pre_ping=True)
        tables_after = set(inspect(test_engine).get_table_names())
        assert "ci_analysis_report_snapshots" not in tables_after
        assert "ci_mapping_reviews" in tables_after
        assert "ci_mapping_overrides" in tables_after
        assert "ci_mapping_history" in tables_after
        with test_engine.connect() as connection:
            assert_current_database(connection, MODULE12_TEST_DATABASE)
            trigger = connection.execute(
                text(
                    "SELECT 1 FROM pg_trigger WHERE tgname = 'ci_m12_snapshots_immutable'"
                )
            ).scalar()
            function = connection.execute(
                text(
                    "SELECT 1 FROM pg_proc WHERE proname = 'ci_m12_reject_snapshot_mutation'"
                )
            ).scalar()
            version = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert trigger is None
        assert function is None
        assert version == "20260304_0001"
    finally:
        if test_engine is not None:
            test_engine.dispose()
        if owned:
            _drop_owned_database(admin, owned)
        with admin.connect() as connection:
            assert_current_database(connection, MAINTENANCE_DATABASE)
            still_there = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": MODULE12_TEST_DATABASE},
            ).scalar()
            developer = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = 'nexora_ci'")
            ).scalar()
        admin.dispose()
        if owned:
            assert still_there is None
        assert developer == 1
