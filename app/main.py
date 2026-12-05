"""FastAPI application entrypoint for LeaveFlow."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
import os
from pathlib import Path
import sys

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.agents.providers.base import AgentProvider
from app.calendar_rules import current_org_date
from app.db.session import (
    build_engine,
    build_session_factory,
    get_database_url,
)
from app.errors import LeaveFlowError, register_error_handlers
from app.routes.agent import router as agent_router
from app.routes.employees import router as employees_router
from app.routes.holidays import router as holidays_router
from app.routes.leave_requests import router as leave_requests_router
from app.routes.leave_types import router as leave_types_router
from app.routes.me import router as me_router
from app.schemas import LivenessResponse, ReadinessResponse


def _load_dotenv_defaults() -> None:
    """Populate unset environment variables from local .env outside pytest runs."""
    if "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ:
        return
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def create_app(
    database_url: str | None = None,
    today_provider: Callable[[], date] | None = None,
    static_dir: str | Path | None = None,
    agent_provider: AgentProvider | None = None,
    require_confirmation: bool | None = None,
) -> FastAPI:
    """Build and configure the LeaveFlow FastAPI application."""
    _load_dotenv_defaults()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        resolved_url = get_database_url(database_url)
        engine = build_engine(resolved_url) if resolved_url else None
        application.state.engine = engine
        application.state.session_factory = (
            build_session_factory(engine) if engine is not None else None
        )
        application.state.today_provider = today_provider or current_org_date
        application.state.agent_provider = agent_provider
        application.state.agent_dispatch_hook = None
        application.state.agent_require_confirmation = require_confirmation
        try:
            yield
        finally:
            if engine is not None:
                engine.dispose()

    application = FastAPI(
        title="LeaveFlow API",
        version="0.1.0",
        description="Backend-first leave management service.",
        lifespan=lifespan,
    )
    register_error_handlers(application)
    application.include_router(me_router)
    application.include_router(employees_router)
    application.include_router(leave_types_router)
    application.include_router(holidays_router)
    application.include_router(leave_requests_router)
    application.include_router(agent_router)

    @application.get(
        "/health/live",
        response_model=LivenessResponse,
        tags=["health"],
        summary="Process liveness probe",
    )
    def health_live() -> LivenessResponse:
        """Report process liveness without touching external dependencies."""
        return LivenessResponse()

    @application.get(
        "/health/ready",
        response_model=ReadinessResponse,
        tags=["health"],
        summary="Database and schema readiness probe",
    )
    def health_ready(request: Request) -> ReadinessResponse:
        """Verify PostgreSQL connectivity and applied Alembic revision."""
        session_factory = getattr(request.app.state, "session_factory", None)
        if session_factory is None:
            raise LeaveFlowError(
                503,
                "DATABASE_NOT_CONFIGURED",
                "Application database URL is not configured",
            )
        try:
            with session_factory() as session:
                session.execute(text("SELECT 1"))
                version_num = session.execute(
                    text("SELECT version_num FROM alembic_version LIMIT 1")
                ).scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise LeaveFlowError(
                503,
                "DATABASE_NOT_READY",
                "Database or migration state is unavailable",
            ) from exc

        if not version_num:
            raise LeaveFlowError(
                503,
                "SCHEMA_NOT_READY",
                "No Alembic revision is recorded in alembic_version",
            )
        return ReadinessResponse(alembic_version=str(version_num))

    resolved_static = (
        Path(static_dir)
        if static_dir is not None
        else (
            Path(os.environ["LEAVEFLOW_STATIC_DIR"])
            if os.environ.get("LEAVEFLOW_STATIC_DIR")
            else None
        )
    )
    if resolved_static is not None and resolved_static.is_dir():
        assets_dir = resolved_static / "assets"
        if assets_dir.is_dir():
            application.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend-assets",
            )
        index_html = resolved_static / "index.html"
        root_resolved = resolved_static.resolve()

        @application.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str) -> Response:
            """Serve built frontend assets at / after API, docs, and health routes."""
            if (
                full_path == "v1"
                or full_path.startswith("v1/")
                or full_path == "health"
                or full_path.startswith("health/")
                or full_path in ("docs", "redoc", "openapi.json")
            ):
                raise HTTPException(status_code=404, detail="Not Found")
            if full_path:
                candidate = (resolved_static / full_path).resolve()
                if candidate.is_relative_to(root_resolved) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_html)

    return application


app = create_app()
