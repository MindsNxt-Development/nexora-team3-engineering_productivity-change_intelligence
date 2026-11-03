import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.models import Commit, Repository

API_ROOT = Path(__file__).resolve().parents[2]
ORIGINAL_TABLES = {
    "repository",
    "branch",
    "commit",
    "pull_request",
    "pr_changed_file",
    "pr_review",
    "task_pr_link",
    "commit_pr_link",
    "code_component",
    "component_dependency",
    "pr_metrics",
    "review_metrics",
    "change_analysis",
    "change_finding",
    "expected_change_scope",
    "actual_change_scope",
    "scope_finding",
}


def _run(
    database_url: str, *args: str, expect_success: bool = True
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    env["PYTHONPATH"] = str(API_ROOT)
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=API_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if expect_success and completed.returncode != 0:
        safe_error = re.sub(
            r"postgres(?:ql)?(?:\+\w+)?://\S+",
            "postgresql://redacted",
            completed.stderr,
        )
        raise AssertionError(safe_error)
    return completed


def _tables(database_url: str) -> set[str]:
    engine = create_engine(database_url)
    names = set(inspect(engine).get_table_names()) - {"alembic_version"}
    engine.dispose()
    return names


def _version(database_url: str) -> str:
    engine = create_engine(database_url)
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    engine.dispose()
    return version


def test_upgrade_and_downgrade_on_an_empty_database(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'phase1.db'}"
    _run(database_url, "upgrade", "head")
    assert _version(database_url) == "eng001_0008"
    phase1_tables = ORIGINAL_TABLES | {
        "contributor_identity",
        "commit_branch",
        "ingestion_receipt",
    }
    head_tables = phase1_tables | {
        "build",
        "build_commit",
        "build_pull_request",
        "deployment",
    }
    assert _tables(database_url) == head_tables
    _run(database_url, "downgrade", "eng001_0007")
    assert _version(database_url) == "eng001_0007"
    assert _tables(database_url) == phase1_tables
    _run(database_url, "downgrade", "eng001_0002")
    assert _version(database_url) == "eng001_0002"
    assert _tables(database_url) == ORIGINAL_TABLES
    _run(database_url, "upgrade", "head")
    assert _version(database_url) == "eng001_0008"


def test_downgrade_refuses_a_commit_with_no_branch_and_keeps_the_row(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'phase1-populated.db'}"
    _run(database_url, "upgrade", "head")
    engine = create_engine(database_url)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        repository = Repository(organization_id=uuid.uuid4())
        session.add(repository)
        session.flush()
        session.add(
            Commit(repository_id=repository.repository_id, branch_id=None, sha="abc123")
        )
        session.commit()
    engine.dispose()

    refused = _run(database_url, "downgrade", "eng001_0004", expect_success=False)
    assert refused.returncode != 0
    assert "were not deleted" in refused.stderr
    assert _version(database_url) == "eng001_0005"
    assert "commit_branch" in _tables(database_url)
    engine = create_engine(database_url)
    with engine.connect() as connection:
        remaining = connection.execute(text('SELECT count(*) FROM "commit"')).scalar()
    engine.dispose()
    assert remaining == 1


def test_postgresql_upgrade_sql_casts_organization_id_without_deleting_rows():
    database_url = "postgresql+psycopg://user:password@localhost:5432/nexora_team3"
    completed = _run(database_url, "upgrade", "eng001_0002:head", "--sql", expect_success=False)
    assert completed.returncode == 0, completed.stderr
    sql = completed.stdout.upper()
    assert "ORGANIZATION_ID::UUID" in sql
    assert "CREATE TABLE BUILD" in sql
    assert "CREATE TABLE DEPLOYMENT" in sql
    assert "ON DELETE NO ACTION" in sql
    assert "DELETE FROM" not in sql
    assert "DROP TABLE REPOSITORY" not in sql
    assert "DROP TABLE COMMIT" not in sql
    assert "CREATE TABLE SERVICE" not in sql
    assert "CREATE TABLE INCIDENT" not in sql
