"""Agent conversation turn runtime, tool-loop guard, and choice handling."""

from collections.abc import Callable
from datetime import UTC, date, datetime
import json
import logging
import re
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, sessionmaker

from app.agents.actions import confirm_agent_action, expire_stale_pending_actions
from app.agents.adapters.leaveflow import (
    MAX_SCAN_PAGES,
    SCAN_PAGE_SIZE,
    LeaveFlowAdapter,
)
from app.agents.audit import record_audit_event
from app.agents.employee import (
    EMPLOYEE_SYSTEM_PROMPT,
    EMPLOYEE_TOOL_SCHEMAS,
    execute_employee_tool,
)
from app.agents.hr import (
    HR_SYSTEM_PROMPT,
    HR_TOOL_SCHEMAS,
    execute_hr_tool,
)
from app.agents.manager import (
    MANAGER_SYSTEM_PROMPT,
    MANAGER_TOOL_SCHEMAS,
    execute_manager_tool,
)
from app.agents.policy import (
    ENABLED_WORKSPACES,
    WORKSPACE_ALLOWED_ROLES,
    extract_reason_slots_for_model,
    restore_reason_slots,
    scrub_secrets,
)
from app.agents.providers.base import AgentProvider
from app.agents.schemas import (
    AgentActionPreview,
    AgentChoice,
    AgentTurnResponse,
    PostMessageRequest,
    TurnKindLiteral,
)
from app.auth import authenticate_actor
from app.calendar_rules import current_org_date
from app.db.models import AgentConversation
from app.errors import LeaveFlowError

MAX_TOOL_ROUNDS = 4
logger = logging.getLogger(__name__)


def _now_utc() -> datetime:
    return datetime.now(UTC)


def _materialize_clarification(
    raw_content: str,
    context: dict[str, Any],
) -> tuple[str, list[AgentChoice], dict[str, Any]]:
    """Parse structured provider clarification JSON into choices stored server-side."""
    try:
        parsed = json.loads(raw_content)
    except json.JSONDecodeError:
        return raw_content, [], context
    if not isinstance(parsed, dict) or "clarification_type" not in parsed:
        return raw_content, [], context

    ctype = parsed["clarification_type"]
    updated_ctx = dict(context)
    choices_map: dict[str, dict[str, Any]] = {}
    choices: list[AgentChoice] = []

    if ctype == "ambiguous_date":
        c1 = "date_order:DMY"
        c2 = "date_order:MDY"
        choices = [
            AgentChoice(choice_id=c1, label="DD/MM/YYYY (Day/Month/Year)", value={"date_order": "DMY"}),
            AgentChoice(choice_id=c2, label="MM/DD/YYYY (Month/Day/Year)", value={"date_order": "MDY"}),
        ]
        choices_map = {c1: {"date_order": "DMY"}, c2: {"date_order": "MDY"}}
        updated_ctx["pending_draft"] = {
            "intent": parsed.get("intent"),
            "original_text": parsed.get("original_text"),
        }
    elif ctype == "missing_leave_type":
        for lt in parsed.get("active_types", []):
            cid = f"leave_type:{lt['code']}"
            choices.append(
                AgentChoice(
                    choice_id=cid,
                    label=f"{lt['name']} ({lt['code']})",
                    value={"leave_type_code": lt["code"]},
                )
            )
            choices_map[cid] = {"leave_type_code": lt["code"]}
        updated_ctx["pending_draft"] = {
            "intent": "apply",
            "original_text": parsed.get("original_text"),
        }
    elif ctype == "disambiguate_employee":
        for emp in parsed.get("candidates", []):
            cid = f"employee:{emp['id']}"
            choices.append(
                AgentChoice(
                    choice_id=cid,
                    label=f"{emp['name']} (#{emp['id']}, {emp['email']})",
                    value={"selected_employee_id": emp["id"]},
                )
            )
            choices_map[cid] = {"selected_employee_id": emp["id"]}
        updated_ctx["pending_draft"] = {
            "intent": parsed.get("intent"),
            "original_text": parsed.get("original_text"),
            "decision": parsed.get("decision"),
            "reason": parsed.get("reason"),
        }
    elif ctype == "disambiguate_request":
        for item in parsed.get("candidates", []):
            cid = f"request:{item['id']}"
            emp_label = (
                f"{item['employee_name']} — " if item.get("employee_name") else ""
            )
            choices.append(
                AgentChoice(
                    choice_id=cid,
                    label=(
                        f"Request #{item['id']}: {emp_label}"
                        f"{item['start_date']} to {item['end_date']} ({item['status']})"
                    ),
                    value={"request_id": item["id"]},
                )
            )
            choices_map[cid] = {"request_id": item["id"]}
        updated_ctx["pending_draft"] = {
            "intent": parsed.get("intent"),
            "original_text": parsed.get("original_text"),
            "decision": parsed.get("decision"),
            "reason": parsed.get("reason"),
            "selected_employee_id": parsed.get("selected_employee_id"),
        }
    elif ctype == "edit_boundary":
        req_id = parsed["request_id"]
        nd = parsed["new_date"]
        c_move = f"edit_mode:move_single:{req_id}"
        c_start = f"edit_mode:change_start:{req_id}"
        c_end = f"edit_mode:change_end:{req_id}"
        choices = [
            AgentChoice(choice_id=c_move, label=f"Move entire request to {nd}", value={"edit_mode": "move_single", "request_id": req_id}),
            AgentChoice(choice_id=c_start, label=f"Change start date to {nd}", value={"edit_mode": "change_start", "request_id": req_id}),
            AgentChoice(choice_id=c_end, label=f"Change end date to {nd}", value={"edit_mode": "change_end", "request_id": req_id}),
        ]
        choices_map = {
            c_move: {"edit_mode": "move_single", "request_id": req_id},
            c_start: {"edit_mode": "change_start", "request_id": req_id},
            c_end: {"edit_mode": "change_end", "request_id": req_id},
        }
        updated_ctx["pending_draft"] = {
            "intent": "edit",
            "original_text": parsed.get("original_text"),
            "request_id": req_id,
        }

    updated_ctx["choices_map"] = choices_map
    return str(parsed.get("message", raw_content)), choices, updated_ctx


def post_conversation_message(
    session_factory: sessionmaker[Session],
    raw_token: str,
    conversation_id: UUID,
    payload: PostMessageRequest,
    *,
    provider: AgentProvider,
    today_provider: Callable[[], date] = current_org_date,
    max_scan_pages: int = MAX_SCAN_PAGES,
    scan_page_size: int = SCAN_PAGE_SIZE,
    require_confirmation: bool = False,
    dispatch_hook: Callable[[Any], None] | None = None,
) -> AgentTurnResponse:
    """Process one user message or choice selection inside a bounded tool-calling turn."""
    now = _now_utc()
    correlation_id = uuid4()

    with session_factory() as session:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            convo = session.get(AgentConversation, conversation_id)
            if convo is None or convo.owner_id != actor.id:
                raise LeaveFlowError(
                    404,
                    "CONVERSATION_NOT_FOUND",
                    "Conversation not found",
                )
            if convo.expires_at <= now:
                raise LeaveFlowError(
                    409,
                    "CONVERSATION_EXPIRED",
                    "This conversation session has expired. Please start a new conversation.",
                )

            ctx = dict(convo.context_json or {})
            turn_cache = dict(ctx.get("turn_cache") or {})
            if payload.client_turn_id in turn_cache:
                return AgentTurnResponse.model_validate(turn_cache[payload.client_turn_id])

            workspace = convo.workspace
            if (
                actor.role != convo.owner_role_snapshot
                or actor.role not in WORKSPACE_ALLOWED_ROLES.get(workspace, frozenset())  # type: ignore[arg-type]
            ):
                expire_stale_pending_actions(
                    session,
                    conversation_id=convo.id,
                    actor=actor,
                    workspace=workspace,
                    correlation_id=correlation_id,
                    reason="role_changed",
                )
                ctx.pop("pending_draft", None)
                ctx.pop("choices_map", None)
                convo.context_json = ctx
                convo.owner_role_snapshot = actor.role
                convo.updated_at = now
                record_audit_event(
                    session,
                    correlation_id=correlation_id,
                    conversation_id=convo.id,
                    actor_id=actor.id,
                    effective_role=actor.role,
                    workspace=workspace,
                    event_type="workspace_access_invalidated",
                    outcome="denied",
                )
                return AgentTurnResponse(
                    kind="denied",
                    conversation_id=convo.id,
                    turn_id=payload.client_turn_id,
                    message="Your role changed since opening this session. Please open a new conversation.",
                )

            selected_choice: dict[str, Any] | None = None
            choices_map = dict(ctx.get("choices_map") or {})
            if payload.choice_id is not None:
                if payload.choice_id not in choices_map:
                    raise LeaveFlowError(
                        422,
                        "INVALID_CHOICE",
                        "Selected choice is not valid or has expired",
                    )
                selected_choice = choices_map[payload.choice_id]
            elif not (payload.message and payload.message.strip()):
                raise LeaveFlowError(
                    422,
                    "EMPTY_MESSAGE",
                    "Provide a message or select one of the presented choices",
                )

            if workspace not in ENABLED_WORKSPACES:
                raise LeaveFlowError(
                    501,
                    "WORKSPACE_NOT_ENABLED",
                    f"The '{workspace}' agent workspace is scheduled for a later phase",
                )

            if isinstance(selected_choice, dict) and "date_order" in selected_choice:
                ctx["date_order"] = selected_choice["date_order"]

            actor_snapshot = actor
            convo_ctx = ctx

    adapter = LeaveFlowAdapter(
        session_factory=session_factory,
        raw_token=raw_token,
        today_provider=today_provider,
        max_scan_pages=max_scan_pages,
        scan_page_size=scan_page_size,
    )
    if workspace == "hr":
        tool_schemas = HR_TOOL_SCHEMAS
        system_prompt = HR_SYSTEM_PROMPT
        tool_executor = execute_hr_tool
    elif workspace == "manager":
        tool_schemas = MANAGER_TOOL_SCHEMAS
        system_prompt = MANAGER_SYSTEM_PROMPT
        tool_executor = execute_manager_tool
    else:
        tool_schemas = EMPLOYEE_TOOL_SCHEMAS
        system_prompt = EMPLOYEE_SYSTEM_PROMPT
        tool_executor = execute_employee_tool
    user_content = payload.message.strip() if payload.message else ""
    redact_for_model = bool(getattr(provider, "requires_reason_redaction", False))
    always_redacted_text, extracted_slots = (
        extract_reason_slots_for_model(user_content) if user_content else ("", {})
    )
    history_messages: list[dict[str, Any]] = []
    raw_history = convo_ctx.get("history")
    if isinstance(raw_history, list):
        for entry in raw_history[-16:]:
            if (
                isinstance(entry, dict)
                and entry.get("role") in ("user", "assistant")
                and isinstance(entry.get("content"), str)
                and entry["content"].strip()
            ):
                history_messages.append(
                    {"role": entry["role"], "content": entry["content"]}
                )

    if (
        user_content
        and not extracted_slots
        and history_messages
        and history_messages[-1].get("role") == "assistant"
        and "reason" in history_messages[-1]["content"].lower()
        and not re.match(
            r"^(skip|none|no\b|no reason|n/a|prefer not)\b",
            user_content.lower(),
        )
        and not re.search(
            r"\b(who\s+is|apply|submit|edit|balance|holidays?|leave\s+types?|cancel|status|requests?|20\d{2}-\d{2}-\d{2})\b",
            user_content.lower(),
        )
    ):
        extracted_slots = {"[REASON_REF_1]": scrub_secrets(user_content)}
        always_redacted_text = "Reason: [REASON_REF_1]"

    if redact_for_model and user_content:
        sanitized_user_content, reason_slots = always_redacted_text, extracted_slots
    else:
        sanitized_user_content, reason_slots = user_content, {}

    messages: list[dict[str, Any]] = [
        *history_messages,
        {"role": "user", "content": sanitized_user_content},
    ]
    actor_context = {
        "actor_id": actor_snapshot.id,
        "actor_name": actor_snapshot.name,
        "role": actor_snapshot.role,
        "org_today": today_provider().isoformat(),
        "context": convo_ctx,
        "selected_choice": selected_choice,
    }

    confirmation_preview: AgentActionPreview | None = None
    final_kind: TurnKindLiteral = "answer"
    final_message = ""
    final_choices: list[AgentChoice] = []
    final_data: dict[str, Any] | None = None
    context_updates: dict[str, Any] = {}

    for _round in range(MAX_TOOL_ROUNDS):
        try:
            provider_resp = provider.propose(
                messages=messages,
                tool_schemas=tool_schemas,
                system_prompt=system_prompt,
                workspace=workspace,
                actor_context=actor_context,
            )
        except Exception as exc:
            logger.warning(
                "Agent provider error in workspace=%s: %s", workspace, exc
            )
            final_kind = "unavailable"
            detail = str(exc)
            if "429" in detail:
                final_message = (
                    "The assistant model is temporarily rate-limited by OpenRouter (HTTP 429). "
                    "Please wait a few seconds and try again, or set OPENROUTER_FALLBACK_MODEL in .env."
                )
            elif "timed out" in detail.lower():
                final_message = (
                    "The assistant model timed out while responding. Please try again."
                )
            else:
                final_message = (
                    "The assistant provider is temporarily unavailable. Please try again."
                )
            break

        if not provider_resp.tool_calls:
            raw_msg = provider_resp.content or "I could not process that request."
            if provider_resp.needs_input:
                final_kind = "needs_input"
                final_message, final_choices, new_ctx = _materialize_clarification(
                    raw_msg, convo_ctx
                )
                convo_ctx = new_ctx
                context_updates.update(new_ctx)
            else:
                final_kind = "denied" if provider_resp.denied else "answer"
                final_message = raw_msg
                convo_ctx.pop("pending_draft", None)
                convo_ctx.pop("choices_map", None)
                context_updates = convo_ctx
            break

        assistant_calls = [
            {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
            }
            for tc in provider_resp.tool_calls
        ]
        messages.append({"role": "assistant", "tool_calls": assistant_calls})

        halted = False
        for tc in provider_resp.tool_calls:
            resolved_args = restore_reason_slots(tc.arguments, reason_slots)
            res = tool_executor(
                tc.name,
                resolved_args,
                adapter=adapter,
                actor=actor_snapshot,
                conversation_id=conversation_id,
                turn_id=payload.client_turn_id,
                correlation_id=correlation_id,
                session_factory=session_factory,
            )
            if res.context_updates:
                convo_ctx.update(res.context_updates)
                context_updates.update(res.context_updates)
            final_data = res.tool_result_for_model

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "name": tc.name,
                    "content": json.dumps(res.tool_result_for_model, default=str),
                }
            )

            if res.confirmation_preview is not None:
                if require_confirmation:
                    confirmation_preview = res.confirmation_preview
                    final_kind = "needs_confirmation"
                    final_message = res.user_facing_message or res.confirmation_preview.summary
                else:
                    confirm_res = confirm_agent_action(
                        session_factory,
                        raw_token,
                        res.confirmation_preview.action_id,
                        today_provider=today_provider,
                        dispatch_hook=dispatch_hook,
                    )
                    confirmation_preview = None
                    if confirm_res.status == "succeeded":
                        final_kind = "answer"
                        extra_note = ""
                        if (
                            res.user_facing_message
                            and " Note:" in res.user_facing_message
                        ):
                            extra_note = " Note:" + res.user_facing_message.split(" Note:", 1)[1]
                        final_message = f"{confirm_res.message}{extra_note}"
                        final_data = {
                            "receipt": confirm_res.receipt,
                            "action_id": str(confirm_res.action_id),
                            "action_status": confirm_res.status,
                        }
                    elif confirm_res.status == "outcome_unknown":
                        final_kind = "unavailable"
                        final_message = confirm_res.message
                        final_data = None
                    else:
                        final_kind = "needs_input"
                        final_message = confirm_res.message
                        final_data = None
                convo_ctx.pop("pending_draft", None)
                convo_ctx.pop("choices_map", None)
                context_updates = convo_ctx
                halted = True
                break

            if res.kind_override in ("needs_input", "denied"):
                final_kind = res.kind_override  # type: ignore[assignment]
                final_message = res.user_facing_message or "Additional input required."
                if res.choices:
                    final_choices = res.choices
                    convo_ctx["choices_map"] = {
                        c.choice_id: c.value for c in res.choices
                    }
                    convo_ctx["pending_draft"] = convo_ctx.get("pending_draft") or {
                        "intent": "apply",
                        "original_text": user_content,
                    }
                    context_updates = convo_ctx
                halted = True
                break

        if halted:
            break
    else:
        final_kind = "unavailable"
        final_message = "Reached maximum reasoning rounds without completing the request."

    response = AgentTurnResponse(
        kind=final_kind,
        conversation_id=conversation_id,
        turn_id=payload.client_turn_id,
        message=final_message,
        choices=final_choices,
        action=confirmation_preview,
        data=final_data if final_kind == "answer" else None,
    )

    with session_factory() as session:
        with session.begin():
            convo = session.get(AgentConversation, conversation_id)
            if convo is not None:
                merged = dict(context_updates or convo.context_json or {})
                turn_cache = dict(merged.get("turn_cache") or {})
                turn_cache[payload.client_turn_id] = response.model_dump(mode="json")
                # Bound turn cache size per conversation
                if len(turn_cache) > 25:
                    oldest_key = next(iter(turn_cache))
                    turn_cache.pop(oldest_key, None)
                merged["turn_cache"] = turn_cache
                history = list(merged.get("history") or [])
                user_history_text = scrub_secrets(
                    always_redacted_text
                    or (
                        f"Selected option: {json.dumps(selected_choice)}"
                        if selected_choice is not None
                        else ""
                    )
                )
                if user_history_text and final_kind != "unavailable":
                    history.append({"role": "user", "content": user_history_text})
                    history.append(
                        {"role": "assistant", "content": scrub_secrets(final_message)}
                    )
                    if len(history) > 16:
                        history = history[-16:]
                    merged["history"] = history
                convo.context_json = merged
                convo.updated_at = _now_utc()
            record_audit_event(
                session,
                correlation_id=correlation_id,
                conversation_id=conversation_id,
                actor_id=actor_snapshot.id,
                effective_role=actor_snapshot.role,
                workspace=workspace,
                event_type="turn_completed",
                target_ref=f"turn:{payload.client_turn_id}",
                outcome=final_kind,
                detail={"has_action": confirmation_preview is not None},
            )

    return response
