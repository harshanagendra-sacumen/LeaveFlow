"""Sanitized persistence helpers for agent_audit_events."""

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AgentAuditEvent


def record_audit_event(
    session: Session,
    *,
    correlation_id: UUID,
    actor_id: int,
    effective_role: str,
    workspace: str,
    event_type: str,
    outcome: str,
    conversation_id: UUID | None = None,
    action_id: UUID | None = None,
    target_ref: str | None = None,
    detail: dict[str, Any] | None = None,
) -> AgentAuditEvent:
    """Insert a sanitized audit record bound to an authenticated actor."""
    row = AgentAuditEvent(
        correlation_id=correlation_id,
        conversation_id=conversation_id,
        action_id=action_id,
        actor_id=actor_id,
        effective_role=effective_role,
        workspace=workspace,
        event_type=event_type,
        target_ref=target_ref,
        outcome=outcome,
        detail_json=detail or {},
    )
    session.add(row)
    session.flush()
    return row


def list_audit_events_for_conversation(
    session: Session,
    *,
    conversation_id: UUID,
    actor_id: int,
) -> list[AgentAuditEvent]:
    """Fetch audit events belonging to an owner's conversation in chronological order."""
    statement = (
        select(AgentAuditEvent)
        .where(
            AgentAuditEvent.conversation_id == conversation_id,
            AgentAuditEvent.actor_id == actor_id,
        )
        .order_by(AgentAuditEvent.id.asc())
    )
    return list(session.scalars(statement))
