"""Bearer token generation, hashing, and request authentication."""

import hashlib
import secrets

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db.models import Employee
from app.errors import LeaveFlowError
from app.repositories.employees import get_employee_by_token_hash

_bearer_scheme = HTTPBearer(auto_error=False)


def generate_token() -> tuple[str, bytes]:
    """Generate a high-entropy opaque bearer token and its SHA-256 digest."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_token(raw_token)


def hash_token(raw_token: str) -> bytes:
    """Compute the SHA-256 digest of a bearer token."""
    return hashlib.sha256(raw_token.encode("utf-8")).digest()


def get_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    """Extract the bearer credential from the Authorization header without DB access."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials.strip()
    ):
        raise LeaveFlowError(
            401,
            "UNAUTHORIZED",
            "Missing or invalid bearer authentication credential",
        )
    return credentials.credentials.strip()


def authenticate_actor(session: Session, raw_token: str) -> Employee:
    """Resolve an active employee for the supplied bearer token inside a transaction."""
    token_hash = hash_token(raw_token)
    employee = get_employee_by_token_hash(session, token_hash)
    if employee is None or not employee.active:
        raise LeaveFlowError(
            401,
            "INVALID_CREDENTIALS",
            "Invalid or inactive authentication credential",
        )
    return employee


def require_hr(actor: Employee) -> None:
    """Ensure the authenticated actor has the HR role."""
    if actor.role != "hr":
        raise LeaveFlowError(
            403,
            "FORBIDDEN",
            "HR role is required for this action",
        )
