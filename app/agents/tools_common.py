"""Shared tool schemas, validators, and sanitization helpers for LeaveFlow agents."""

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.agents.policy import redact_sensitive_reason
from app.agents.schemas import AgentActionPreview, AgentChoice
from app.schemas import LeaveTypeResponse


class StrictToolArgs(BaseModel):
    """Base Pydantic model rejecting unknown arguments from LLM tool calls."""

    model_config = ConfigDict(extra="forbid")


@dataclass
class ToolExecutionResult:
    """Result returned from executing one validated allowlisted agent tool."""

    tool_result_for_model: dict[str, Any]
    context_updates: dict[str, Any] | None = None
    confirmation_preview: AgentActionPreview | None = None
    user_facing_message: str | None = None
    choices: list[AgentChoice] | None = None
    kind_override: str | None = None


def match_leave_type(
    leave_types: list[LeaveTypeResponse],
    code_or_name: str,
) -> LeaveTypeResponse | None:
    """Resolve a leave type by case-insensitive code or display name."""
    target = code_or_name.strip().lower()
    for lt in leave_types:
        if lt.code.lower() == target or lt.name.lower() == target:
            return lt
    return None


def sanitize_request_for_model(req_dict: dict[str, Any]) -> dict[str, Any]:
    """Redact free-text personal/medical reasons before sending request JSON to an LLM."""
    sanitized = dict(req_dict)
    sanitized["reason"] = redact_sensitive_reason(sanitized.get("reason"))
    return sanitized


def format_day_count(count: int) -> str:
    """Format an integer working-day count consistently."""
    return f"{count} working day" if count == 1 else f"{count} working days"
