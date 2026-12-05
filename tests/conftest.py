"""Shared pytest fixtures for isolated PostgreSQL integration tests."""

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import build_engine, build_session_factory


def _require_test_url(var_name: str) -> str:
    url = os.environ.get(var_name)
    if not url:
        pytest.skip(f"{var_name} is not set for PostgreSQL integration tests")
    return url


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Application-role URL pointing to the isolated PostgreSQL test database."""
    return _require_test_url("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def test_migration_url() -> str:
    """Owner-role URL pointing to the isolated PostgreSQL test database."""
    return _require_test_url("TEST_MIGRATION_DATABASE_URL")


@pytest.fixture(scope="session", autouse=True)
def select_test_database_urls(
    test_database_url: str,
    test_migration_url: str,
) -> Iterator[None]:
    """Ensure process-wide env vars target the isolated test DB during pytest."""
    prev_db = os.environ.get("DATABASE_URL")
    prev_mig = os.environ.get("MIGRATION_DATABASE_URL")
    os.environ["DATABASE_URL"] = test_database_url
    os.environ["MIGRATION_DATABASE_URL"] = test_migration_url
    try:
        yield
    finally:
        if prev_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db
        if prev_mig is None:
            os.environ.pop("MIGRATION_DATABASE_URL", None)
        else:
            os.environ["MIGRATION_DATABASE_URL"] = prev_mig


@pytest.fixture(scope="session")
def owner_engine(test_migration_url: str) -> Iterator[Engine]:
    """Engine using the owner role for safe test database cleanup."""
    engine = build_engine(test_migration_url)
    with engine.connect() as conn:
        db_name, db_user = conn.execute(
            text("SELECT current_database(), current_user")
        ).one()
    assert db_name == "leaveflow_test", (
        f"Refusing to run destructive test setup on database {db_name!r}"
    )
    assert db_user == "lf_owner"
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def app_engine(test_database_url: str) -> Iterator[Engine]:
    """Engine using the restricted application role lf_api."""
    engine = build_engine(test_database_url)
    with engine.connect() as conn:
        db_name, db_user = conn.execute(
            text("SELECT current_database(), current_user")
        ).one()
    assert db_name == "leaveflow_test"
    assert db_user == "lf_api"
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def app_session_factory(app_engine: Engine) -> sessionmaker[Session]:
    """Session factory bound to the lf_api test engine."""
    return build_session_factory(app_engine)


@pytest.fixture()
def clean_db(owner_engine: Engine) -> Iterator[None]:
    """Truncate all business tables on leaveflow_test before each DB test."""
    with owner_engine.begin() as conn:
        db_name = conn.execute(text("SELECT current_database()")).scalar_one()
        assert db_name == "leaveflow_test"
        conn.execute(
            text(
                "TRUNCATE TABLE agent_audit_events, agent_actions, agent_conversations, "
                "request_workdays, leave_requests, balances, "
                "holidays, leave_types, api_tokens, employees "
                "RESTART IDENTITY CASCADE"
            )
        )
    yield
