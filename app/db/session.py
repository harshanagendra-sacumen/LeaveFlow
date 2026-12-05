"""SQLAlchemy engine and session factory management."""

import os
from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def build_engine(database_url: str) -> Engine:
    """Create a pooled synchronous PostgreSQL engine at READ COMMITTED."""
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=10,
        isolation_level="READ COMMITTED",
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a sessionmaker bound to the given engine."""
    return sessionmaker(engine, expire_on_commit=False)


def get_database_url(explicit_url: str | None = None) -> str | None:
    """Resolve the application database URL from an explicit override or env."""
    if explicit_url is not None:
        return explicit_url
    return os.environ.get("DATABASE_URL")


def get_session(request: Request) -> Iterator[Session]:
    """Yield a request-scoped SQLAlchemy session from application state."""
    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state,
        "session_factory",
        None,
    )
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured")
    with session_factory() as session:
        yield session
