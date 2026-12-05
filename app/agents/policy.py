"""Server-side role/workspace authorization, consent hashing, and privacy helpers."""

import hashlib
import json
import re
from typing import Any

from app.agents.schemas import AgentWorkspaceLiteral
from app.db.models import Employee
from app.errors import LeaveFlowError

WORKSPACE_ALLOWED_ROLES: dict[AgentWorkspaceLiteral, frozenset[str]] = {
    "employee": frozenset({"employee", "manager", "hr"}),
    "manager": frozenset({"manager"}),
    "hr": frozenset({"hr"}),
}

ENABLED_WORKSPACES: frozenset[AgentWorkspaceLiteral] = frozenset({"employee", "manager", "hr"})


def resolve_workspace_for_actor(
    actor: Employee,
    requested_workspace: AgentWorkspaceLiteral | None,
) -> AgentWorkspaceLiteral:
    """Resolve and authorize the effective agent workspace for the caller."""
    default_ws: AgentWorkspaceLiteral = (
        "hr"
        if actor.role == "hr"
        else ("manager" if actor.role == "manager" else "employee")
    )
    workspace: AgentWorkspaceLiteral = (
        requested_workspace if requested_workspace is not None else default_ws
    )
    allowed_roles = WORKSPACE_ALLOWED_ROLES[workspace]
    if actor.role not in allowed_roles:
        raise LeaveFlowError(
            403,
            "FORBIDDEN",
            f"Role '{actor.role}' is not permitted to open the '{workspace}' agent workspace",
        )
    if workspace not in ENABLED_WORKSPACES:
        raise LeaveFlowError(
            501,
            "WORKSPACE_NOT_ENABLED",
            f"The '{workspace}' agent workspace is scheduled for a later phase",
        )
    return workspace


def redact_sensitive_reason(reason: str | None) -> str | None:
    """Replace free-text personal/medical leave reasons with an opaque marker for LLM/log boundaries."""
    if reason is None:
        return None
    if not reason.strip():
        return None
    return "[REDACTED_REASON]"


def summarize_reason_metadata(reason: str | None) -> dict[str, Any]:
    """Produce non-sensitive length metadata for audit logs without storing raw prose."""
    cleaned = reason.strip() if isinstance(reason, str) else ""
    return {
        "has_reason": bool(cleaned),
        "reason_length": len(cleaned),
    }


def compute_preview_digest(
    *,
    owner_id: int,
    workspace: str,
    action_type: str,
    target_resource_id: str,
    payload: dict[str, Any],
    observed_snapshot: dict[str, Any],
) -> bytes:
    """Compute a deterministic SHA-256 digest binding consent to exact fields and state."""
    canonical = json.dumps(
        {
            "owner_id": owner_id,
            "workspace": workspace,
            "action_type": action_type,
            "target_resource_id": target_resource_id,
            "payload": payload,
            "observed_snapshot": observed_snapshot,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).digest()


_SECRET_PATTERN = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._-]+|sk-or-[A-Za-z0-9_-]+)",
    flags=re.IGNORECASE,
)
_ANY_REASON_REF_PATTERN = re.compile(r"\[REASON_REF_[A-Za-z0-9_-]*\]")
_REASON_CLAUSE_PATTERN = re.compile(
    r"(\b(?:due to|because of|reason\s*[:=])\s*)(.+?)($|[.?!]\s)",
    flags=re.IGNORECASE,
)


def scrub_secrets(text: str) -> str:
    """Remove accidental bearer or API-key credentials from text before LLM transport/logging."""
    return _SECRET_PATTERN.sub("[REDACTED_SECRET]", text)


def extract_reason_slots_for_model(text: str) -> tuple[str, dict[str, str]]:
    """Replace user-entered reason prose with opaque references before remote LLM calls."""
    cleaned = scrub_secrets(text)
    slots: dict[str, str] = {}
    match = _REASON_CLAUSE_PATTERN.search(cleaned)
    if match:
        raw_reason = match.group(2).strip().rstrip(".")
        if raw_reason:
            token_ref = "[REASON_REF_1]"
            slots[token_ref] = raw_reason
            cleaned = (
                cleaned[: match.start(2)]
                + token_ref
                + cleaned[match.end(2) :]
            )
    return cleaned, slots


def restore_reason_slots(
    arguments: dict[str, Any],
    slots: dict[str, str],
) -> dict[str, Any]:
    """Resolve opaque reason references back to local text and strip unbacked placeholders."""
    if "reason" not in arguments:
        return arguments
    val = arguments.get("reason")
    if isinstance(val, str):
        updated = dict(arguments)
        for ref, original in slots.items():
            if ref in val:
                val = val.replace(ref, original)
        # Strip any synthetic [REASON_REF_*] placeholder hallucinated by a remote model.
        val = _ANY_REASON_REF_PATTERN.sub("", val).strip()
        updated["reason"] = val or None
        return updated
    return arguments
