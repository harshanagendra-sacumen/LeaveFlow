"""Pydantic schemas for the LeaveFlow AI agent gateway endpoints."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas import ErrorResponse, RoleLiteral

AgentWorkspaceLiteral = Literal["employee", "manager", "hr"]
TurnKindLiteral = Literal[
    "answer",
    "needs_input",
    "needs_confirmation",
    "denied",
    "unavailable",
]
ActionStatusLiteral = Literal[
    "awaiting_confirmation",
    "executing",
    "succeeded",
    "failed",
    "expired",
    "dismissed",
    "outcome_unknown",
]


class CreateConversationRequest(BaseModel):
    """Request to open an owner-bound AI agent conversation."""

    workspace: AgentWorkspaceLiteral | None = None


class ConversationResponse(BaseModel):
    """Metadata for an opened agent conversation."""

    conversation_id: UUID
    workspace: AgentWorkspaceLiteral
    actor_id: int
    role: RoleLiteral
    expires_at: datetime
    provider_mode: Literal["openrouter", "scripted"] = "scripted"
    model_name: str | None = None


class PostMessageRequest(BaseModel):
    """Turn input containing a natural-language prompt or server choice selection."""

    message: str | None = Field(default=None, max_length=2000)
    choice_id: str | None = Field(default=None, max_length=128)
    client_turn_id: str = Field(min_length=1, max_length=128)

    @field_validator("client_turn_id")
    @classmethod
    def validate_client_turn_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("client_turn_id must not be blank")
        return cleaned


class AgentChoice(BaseModel):
    """Server-supplied disambiguation choice sent to the chat client."""

    choice_id: str
    label: str
    value: dict[str, Any] = Field(default_factory=dict)


class AgentActionPreview(BaseModel):
    """Pending single-use confirmation proposal awaiting user gesture."""

    action_id: UUID
    action_type: str
    summary: str
    target: dict[str, Any]
    effects: list[str]
    expires_at: datetime
    choices: list[str] = Field(default_factory=lambda: ["Confirm", "Dismiss"])


class AgentTurnResponse(BaseModel):
    """Structured gateway turn response."""

    kind: TurnKindLiteral
    conversation_id: UUID
    turn_id: str
    message: str
    choices: list[AgentChoice] = Field(default_factory=list)
    action: AgentActionPreview | None = None
    data: dict[str, Any] | None = None


class ActionConfirmRequest(BaseModel):
    """Optional confirmation body (empty JSON or {} allowed)."""

    confirm_token: str | None = None


class ActionConfirmResponse(BaseModel):
    """Result of executing a single-use confirmed action."""

    action_id: UUID
    status: ActionStatusLiteral
    message: str
    receipt: dict[str, Any] | None = None
    error: ErrorResponse | None = None


class ActionDismissResponse(BaseModel):
    """Result of dismissing a pending action without domain side effects."""

    action_id: UUID
    status: Literal["dismissed"] = "dismissed"
    message: str


class AgentActionSummary(BaseModel):
    """Sanitized representation of a persisted agent action."""

    action_id: UUID
    action_type: str
    target_resource_type: str
    target_resource_id: str
    summary: str
    status: ActionStatusLiteral
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    receipt: dict[str, Any] | None = None


class AgentAuditSummary(BaseModel):
    """Sanitized representation of a persisted agent audit event."""

    id: int
    correlation_id: UUID
    action_id: UUID | None
    actor_id: int
    effective_role: str
    workspace: str
    event_type: str
    target_ref: str | None
    outcome: str
    detail: dict[str, Any]
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    """Current conversation state, pending/recent actions, and audit trail."""

    conversation_id: UUID
    workspace: AgentWorkspaceLiteral
    actor_id: int
    role: RoleLiteral
    created_at: datetime
    expires_at: datetime
    actions: list[AgentActionSummary]
    audit_events: list[AgentAuditSummary]
