"""Conversation persistence, single-use confirmation state machine, and reconciliation."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.agents.adapters.leaveflow import LeaveFlowAdapter
from app.agents.audit import list_audit_events_for_conversation, record_audit_event
from app.agents.policy import (
    WORKSPACE_ALLOWED_ROLES,
    compute_preview_digest,
    resolve_workspace_for_actor,
    summarize_reason_metadata,
)
from app.agents.schemas import (
    ActionConfirmResponse,
    ActionDismissResponse,
    AgentActionPreview,
    AgentActionSummary,
    AgentAuditSummary,
    AgentWorkspaceLiteral,
    ConversationDetailResponse,
    ConversationResponse,
)
from app.auth import authenticate_actor
from app.calendar_rules import current_org_date
from app.db.models import AgentAction, AgentConversation, Employee
from app.errors import LeaveFlowError
from app.schemas import (
    EmployeeCreateRequest,
    EmployeeUpdateRequest,
    ErrorResponse,
    HolidayCreateRequest,
    HolidayUpdateRequest,
    LeaveRequestCreateRequest,
    LeaveRequestResponse,
    LeaveRequestUpdateRequest,
    LeaveTypeCreateRequest,
    LeaveTypeUpdateRequest,
    RoleLiteral,
)

CONVERSATION_TTL = timedelta(hours=2)
ACTION_PREVIEW_TTL = timedelta(minutes=5)


class DispatchTimeoutError(RuntimeError):
    """Raised when a downstream LeaveFlow commit has unknown transport outcome."""


def _now_utc() -> datetime:
    return datetime.now(UTC)


def expire_stale_pending_actions(
    session: Session,
    *,
    conversation_id: UUID,
    actor: Employee,
    workspace: str,
    correlation_id: UUID,
    reason: str,
) -> int:
    """Expire awaiting_confirmation actions in a conversation when context or role changes."""
    statement = (
        update(AgentAction)
        .where(
            AgentAction.conversation_id == conversation_id,
            AgentAction.owner_id == actor.id,
            AgentAction.status == "awaiting_confirmation",
        )
        .values(status="expired", decided_at=_now_utc())
        .returning(AgentAction.id)
    )
    expired_ids = list(session.scalars(statement))
    for action_id in expired_ids:
        record_audit_event(
            session,
            correlation_id=correlation_id,
            conversation_id=conversation_id,
            action_id=action_id,
            actor_id=actor.id,
            effective_role=actor.role,
            workspace=workspace,
            event_type="action_expired",
            target_ref=f"agent_action:{action_id}",
            outcome="expired",
            detail={"reason": reason},
        )
    return len(expired_ids)


def create_agent_conversation(
    session_factory: sessionmaker[Session],
    raw_token: str,
    requested_workspace: AgentWorkspaceLiteral | None = None,
) -> ConversationResponse:
    """Authenticate caller, verify workspace entitlement, and create owner-bound conversation."""
    now = _now_utc()
    with session_factory() as session:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            workspace = resolve_workspace_for_actor(actor, requested_workspace)
            convo = AgentConversation(
                owner_id=actor.id,
                owner_role_snapshot=actor.role,
                workspace=workspace,
                context_json={},
                created_at=now,
                updated_at=now,
                expires_at=now + CONVERSATION_TTL,
            )
            session.add(convo)
            session.flush()
            record_audit_event(
                session,
                correlation_id=uuid4(),
                conversation_id=convo.id,
                actor_id=actor.id,
                effective_role=actor.role,
                workspace=workspace,
                event_type="conversation_created",
                target_ref=f"conversation:{convo.id}",
                outcome="succeeded",
            )
            role_val: RoleLiteral = actor.role  # type: ignore[assignment]
            return ConversationResponse(
                conversation_id=convo.id,
                workspace=workspace,
                actor_id=actor.id,
                role=role_val,
                expires_at=convo.expires_at,
            )


def get_agent_conversation_detail(
    session_factory: sessionmaker[Session],
    raw_token: str,
    conversation_id: UUID,
) -> ConversationDetailResponse:
    """Return conversation metadata, actions, and audit events strictly to the owner."""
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
            actions = list(
                session.scalars(
                    select(AgentAction)
                    .where(
                        AgentAction.conversation_id == conversation_id,
                        AgentAction.owner_id == actor.id,
                    )
                    .order_by(AgentAction.created_at.asc(), AgentAction.id.asc())
                )
            )
            audits = list_audit_events_for_conversation(
                session,
                conversation_id=conversation_id,
                actor_id=actor.id,
            )
            ws: AgentWorkspaceLiteral = convo.workspace  # type: ignore[assignment]
            role_val: RoleLiteral = actor.role  # type: ignore[assignment]
            return ConversationDetailResponse(
                conversation_id=convo.id,
                workspace=ws,
                actor_id=actor.id,
                role=role_val,
                created_at=convo.created_at,
                expires_at=convo.expires_at,
                actions=[
                    AgentActionSummary(
                        action_id=a.id,
                        action_type=a.action_type,
                        target_resource_type=a.target_resource_type,
                        target_resource_id=a.target_resource_id,
                        summary=a.summary_text,
                        status=a.status,  # type: ignore[arg-type]
                        created_at=a.created_at,
                        expires_at=a.expires_at,
                        decided_at=a.decided_at,
                        receipt=a.receipt_json,
                    )
                    for a in actions
                ],
                audit_events=[
                    AgentAuditSummary(
                        id=ev.id,
                        correlation_id=ev.correlation_id,
                        action_id=ev.action_id,
                        actor_id=ev.actor_id,
                        effective_role=ev.effective_role,
                        workspace=ev.workspace,
                        event_type=ev.event_type,
                        target_ref=ev.target_ref,
                        outcome=ev.outcome,
                        detail=ev.detail_json,
                        created_at=ev.created_at,
                    )
                    for ev in audits
                ],
            )


def create_pending_action(
    session_factory: sessionmaker[Session],
    *,
    conversation_id: UUID,
    actor: Employee,
    workspace: str,
    turn_id: str,
    correlation_id: UUID,
    action_type: str,
    target_resource_type: str,
    target_resource_id: str,
    payload: dict[str, Any],
    observed_snapshot: dict[str, Any],
    summary_text: str,
    effects: list[str],
    reason_for_audit: str | None = None,
) -> AgentActionPreview:
    """Persist an awaiting_confirmation action bound to actor, payload, and observed snapshot."""
    now = _now_utc()
    expires_at = now + ACTION_PREVIEW_TTL
    digest = compute_preview_digest(
        owner_id=actor.id,
        workspace=workspace,
        action_type=action_type,
        target_resource_id=target_resource_id,
        payload=payload,
        observed_snapshot=observed_snapshot,
    )
    with session_factory() as session:
        with session.begin():
            expire_stale_pending_actions(
                session,
                conversation_id=conversation_id,
                actor=actor,
                workspace=workspace,
                correlation_id=correlation_id,
                reason="superseded_by_new_proposal",
            )
            action = AgentAction(
                conversation_id=conversation_id,
                owner_id=actor.id,
                turn_id=turn_id,
                action_type=action_type,
                target_resource_type=target_resource_type,
                target_resource_id=target_resource_id,
                payload_json=payload,
                observed_snapshot_json=observed_snapshot,
                preview_digest=digest,
                summary_text=summary_text,
                status="awaiting_confirmation",
                created_at=now,
                expires_at=expires_at,
            )
            session.add(action)
            session.flush()
            audit_detail = {
                "action_type": action_type,
                "target_resource_id": target_resource_id,
                **summarize_reason_metadata(reason_for_audit),
            }
            record_audit_event(
                session,
                correlation_id=correlation_id,
                conversation_id=conversation_id,
                action_id=action.id,
                actor_id=actor.id,
                effective_role=actor.role,
                workspace=workspace,
                event_type="action_proposed",
                target_ref=f"{target_resource_type}:{target_resource_id}",
                outcome="awaiting_confirmation",
                detail=audit_detail,
            )
            return AgentActionPreview(
                action_id=action.id,
                action_type=action_type,
                summary=summary_text,
                target={
                    "resource_type": target_resource_type,
                    "resource_id": target_resource_id,
                    **observed_snapshot,
                },
                effects=effects,
                expires_at=expires_at,
                choices=["Confirm", "Dismiss"],
            )


def dismiss_agent_action(
    session_factory: sessionmaker[Session],
    raw_token: str,
    action_id: UUID,
) -> ActionDismissResponse:
    """Dismiss a pending confirmation action without touching LeaveFlow domain records."""
    now = _now_utc()
    correlation_id = uuid4()
    with session_factory() as session:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            action = session.get(AgentAction, action_id)
            if action is None or action.owner_id != actor.id:
                raise LeaveFlowError(404, "ACTION_NOT_FOUND", "Action not found")
            convo = session.get(AgentConversation, action.conversation_id)
            workspace = convo.workspace if convo is not None else "employee"

            claimed = session.scalar(
                update(AgentAction)
                .where(
                    AgentAction.id == action_id,
                    AgentAction.owner_id == actor.id,
                    AgentAction.status == "awaiting_confirmation",
                )
                .values(status="dismissed", decided_at=now)
                .returning(AgentAction)
            )
            if claimed is None:
                raise LeaveFlowError(
                    409,
                    "INVALID_STATE",
                    f"Action cannot be dismissed in status '{action.status}'",
                )

            record_audit_event(
                session,
                correlation_id=correlation_id,
                conversation_id=action.conversation_id,
                action_id=action.id,
                actor_id=actor.id,
                effective_role=actor.role,
                workspace=workspace,
                event_type="action_dismissed",
                target_ref=f"{action.target_resource_type}:{action.target_resource_id}",
                outcome="dismissed",
            )
            return ActionDismissResponse(
                action_id=action.id,
                message="Proposal dismissed. No LeaveFlow record was changed.",
            )


def _check_snapshot_unchanged(
    adapter: LeaveFlowAdapter,
    action: AgentAction,
) -> LeaveRequestResponse | None:
    """Verify target request still matches observed preview snapshot before edit/cancel/decide."""
    if action.action_type not in ("edit_leave", "cancel_leave", "decide_leave"):
        return None
    req_id = int(action.target_resource_id)
    current = adapter.get_leave_request(req_id)
    snap = action.observed_snapshot_json
    mismatches: list[str] = []
    if current.status != snap.get("status"):
        mismatches.append("status")
    if current.leave_type_id != snap.get("leave_type_id"):
        mismatches.append("leave_type_id")
    if current.start_date.isoformat() != snap.get("start_date"):
        mismatches.append("start_date")
    if current.end_date.isoformat() != snap.get("end_date"):
        mismatches.append("end_date")
    if current.reason != snap.get("reason"):
        mismatches.append("reason")
    if mismatches:
        raise LeaveFlowError(
            409,
            "STALE_PREVIEW",
            "Request changed since preview ("
            + ", ".join(mismatches)
            + f"); current status is {current.status}. Please request a fresh preview.",
        )
    return current


def _dispatch_action(
    adapter: LeaveFlowAdapter,
    action: AgentAction,
) -> tuple[int, dict[str, Any]]:
    """Execute the validated LeaveFlow domain operation for an agent action."""
    if action.action_type == "apply_leave":
        try:
            payload = LeaveRequestCreateRequest.model_validate(action.payload_json)
        except ValidationError as exc:
            raise LeaveFlowError(422, "VALIDATION_ERROR", str(exc)) from exc
        created = adapter.submit_leave_request(payload)
        receipt = created.model_dump(mode="json")
        receipt.pop("reason", None)
        return 201, receipt

    if action.action_type == "edit_leave":
        _check_snapshot_unchanged(adapter, action)
        req_id = int(action.target_resource_id)
        try:
            payload = LeaveRequestUpdateRequest.model_validate(action.payload_json)
        except ValidationError as exc:
            raise LeaveFlowError(422, "VALIDATION_ERROR", str(exc)) from exc
        updated = adapter.edit_leave_request(req_id, payload)
        receipt = updated.model_dump(mode="json")
        receipt.pop("reason", None)
        return 200, receipt

    if action.action_type == "cancel_leave":
        _check_snapshot_unchanged(adapter, action)
        req_id = int(action.target_resource_id)
        cancelled = adapter.cancel_leave_request(req_id)
        receipt = cancelled.model_dump(mode="json")
        receipt.pop("reason", None)
        return 200, receipt

    if action.action_type == "decide_leave":
        _check_snapshot_unchanged(adapter, action)
        req_id = int(action.target_resource_id)
        decision = action.payload_json.get("decision")
        if decision == "approve":
            decided = adapter.approve_leave_request(req_id)
        elif decision == "reject":
            decided = adapter.reject_leave_request(req_id)
        else:
            raise LeaveFlowError(422, "INVALID_DECISION", f"Unsupported decision '{decision}'")
        receipt = decided.model_dump(mode="json")
        receipt.pop("reason", None)
        if action.payload_json.get("requested_reason"):
            receipt["reason_persisted"] = False
        return 200, receipt

    if action.action_type == "bulk_decide_leave":
        decision = action.payload_json.get("decision")
        raw_ids = action.payload_json.get("request_ids") or []
        if decision not in ("approve", "reject"):
            raise LeaveFlowError(422, "INVALID_DECISION", f"Unsupported decision '{decision}'")
        visible = adapter.list_employees()
        allowed_emp_ids = {
            emp.id
            for emp in visible
            if emp.id != action.owner_id and emp.manager_id == action.owner_id
        }
        decided_items: list[dict[str, Any]] = []
        failed_items: list[dict[str, Any]] = []
        for raw_id in raw_ids:
            req_id = int(raw_id)
            try:
                current = adapter.get_leave_request(req_id)
                if current.employee_id not in allowed_emp_ids:
                    raise LeaveFlowError(
                        403,
                        "FORBIDDEN",
                        f"Employee for request #{req_id} is not a current direct report",
                    )
                if current.status != "PENDING":
                    raise LeaveFlowError(
                        409,
                        "INVALID_STATE",
                        f"Request #{req_id} is in {current.status} status",
                    )
                decided = (
                    adapter.approve_leave_request(req_id)
                    if decision == "approve"
                    else adapter.reject_leave_request(req_id)
                )
                item_dict = decided.model_dump(mode="json")
                item_dict.pop("reason", None)
                decided_items.append(item_dict)
            except LeaveFlowError as exc:
                failed_items.append({"request_id": req_id, "error": exc.message})

        if not decided_items:
            detail_msg = failed_items[0]["error"] if failed_items else "No pending requests matched"
            raise LeaveFlowError(409, "BULK_DECISION_FAILED", detail_msg)

        bulk_receipt: dict[str, Any] = {
            "decision": decision,
            "status": "APPROVED" if decision == "approve" else "REJECTED",
            "count": len(decided_items),
            "request_ids": [int(it["id"]) for it in decided_items],
            "decided": decided_items,
            "failed": failed_items,
        }
        if action.payload_json.get("requested_reason"):
            bulk_receipt["reason_persisted"] = False
        return 200, bulk_receipt

    if action.action_type == "hr_employee_write":
        op = action.payload_json.get("operation")
        body = action.payload_json.get("body") or {}
        if op == "create":
            created_emp = adapter.create_employee(
                EmployeeCreateRequest.model_validate(body)
            )
            return 201, created_emp.model_dump(mode="json")
        target_id = int(action.target_resource_id)
        if op == "update":
            updated_emp = adapter.update_employee(
                target_id, EmployeeUpdateRequest.model_validate(body)
            )
            return 200, updated_emp.model_dump(mode="json")
        if op == "deactivate":
            adapter.deactivate_employee(target_id)
            deactivated = adapter.get_employee(target_id)
            return 200, deactivated.model_dump(mode="json")
        raise LeaveFlowError(422, "VALIDATION_ERROR", f"Unsupported employee op '{op}'")

    if action.action_type == "hr_leave_type_write":
        op = action.payload_json.get("operation")
        body = action.payload_json.get("body") or {}
        if op == "create":
            created_lt = adapter.create_leave_type(
                LeaveTypeCreateRequest.model_validate(body)
            )
            return 201, created_lt.model_dump(mode="json")
        target_lt_id = int(action.target_resource_id)
        if op == "update":
            updated_lt = adapter.update_leave_type(
                target_lt_id, LeaveTypeUpdateRequest.model_validate(body)
            )
            return 200, updated_lt.model_dump(mode="json")
        if op == "retire":
            adapter.retire_leave_type(target_lt_id)
            retired = next(
                (lt for lt in adapter.list_leave_types() if lt.id == target_lt_id),
                None,
            )
            return 200, (
                retired.model_dump(mode="json")
                if retired is not None
                else {"id": target_lt_id, "active": False}
            )
        raise LeaveFlowError(422, "VALIDATION_ERROR", f"Unsupported leave-type op '{op}'")

    if action.action_type == "hr_holiday_write":
        op = action.payload_json.get("operation")
        body = action.payload_json.get("body") or {}
        if op == "create":
            created_h = adapter.create_holiday(HolidayCreateRequest.model_validate(body))
            return 201, created_h.model_dump(mode="json")
        target_day = date.fromisoformat(action.target_resource_id)
        if op == "update":
            updated_h = adapter.update_holiday(
                target_day, HolidayUpdateRequest.model_validate(body)
            )
            return 200, updated_h.model_dump(mode="json")
        if op == "delete":
            adapter.delete_holiday(target_day)
            return 204, {"day": target_day.isoformat(), "deleted": True}
        raise LeaveFlowError(422, "VALIDATION_ERROR", f"Unsupported holiday op '{op}'")

    raise LeaveFlowError(501, "UNSUPPORTED_ACTION", f"Unsupported action '{action.action_type}'")


def _format_success_message(action: AgentAction, receipt: dict[str, Any]) -> str:
    req_id = receipt.get("id", action.target_resource_id)
    status_val = receipt.get("status", "UNKNOWN")
    if action.action_type == "apply_leave":
        days = receipt.get("chargeable_days", 0)
        day_label = "working day" if days == 1 else "working days"
        return (
            f"Request #{req_id} was submitted ({receipt.get('start_date')} to "
            f"{receipt.get('end_date')}, {days} {day_label}). Status: {status_val}. "
            "Your leave balance remains unchanged until manager approval."
        )
    if action.action_type == "edit_leave":
        days = receipt.get("chargeable_days", 0)
        return (
            f"Request #{req_id} was updated ({receipt.get('start_date')} to "
            f"{receipt.get('end_date')}, {days} working days). Status: {status_val}."
        )
    if action.action_type == "cancel_leave":
        return f"Request #{req_id} was cancelled. Status: {status_val}."
    if action.action_type == "decide_leave":
        decision = action.payload_json.get("decision")
        if decision == "approve":
            days = receipt.get("chargeable_days", 0)
            return f"Request #{req_id} was approved ({days} working days). Status: {status_val}."
        note = (
            " (Note: decision reason was not persisted by LeaveFlow.)"
            if action.payload_json.get("requested_reason")
            else ""
        )
        return f"Request #{req_id} was rejected. Status: {status_val}.{note}"
    if action.action_type == "bulk_decide_leave":
        decision = action.payload_json.get("decision")
        verb = "Approved" if decision == "approve" else "Rejected"
        ids = receipt.get("request_ids") or []
        id_str = ", ".join(f"#{i}" for i in ids)
        failed = receipt.get("failed") or []
        note = (
            " (Note: decision reason was not persisted by LeaveFlow.)"
            if action.payload_json.get("requested_reason")
            else ""
        )
        fail_note = (
            f" ({len(failed)} skipped/failed: {'; '.join(f'#{f['request_id']}: {f['error']}' for f in failed)}.)"
            if failed
            else ""
        )
        return (
            f"{verb} {len(ids)} leave request(s) ({id_str}). "
            f"Status: {receipt.get('status', 'UNKNOWN')}.{note}{fail_note}"
        )
    if action.action_type == "hr_employee_write":
        op = action.payload_json.get("operation")
        return f"Employee #{receipt.get('id', action.target_resource_id)} ({receipt.get('name', '')}) {op} completed (active={receipt.get('active')})."
    if action.action_type == "hr_leave_type_write":
        op = action.payload_json.get("operation")
        return f"Leave type #{receipt.get('id', action.target_resource_id)} ({receipt.get('code', '')}) {op} completed (active={receipt.get('active')})."
    if action.action_type == "hr_holiday_write":
        op = action.payload_json.get("operation")
        return f"Holiday {receipt.get('day', action.target_resource_id)} {op} completed."
    return f"Action {action.id} succeeded (status: {status_val})."


def _reconcile_post_dispatch_failure(
    adapter: LeaveFlowAdapter,
    action: AgentAction,
    actor: Employee,
    decided_at: datetime,
) -> tuple[str, dict[str, Any] | None, str]:
    """Reconcile an uncertain transport outcome safely without inventing receipts."""
    if action.action_type in ("cancel_leave", "decide_leave"):
        expected_status = (
            "CANCELLED"
            if action.action_type == "cancel_leave"
            else (
                "APPROVED"
                if action.payload_json.get("decision") == "approve"
                else "REJECTED"
            )
        )
        try:
            current = adapter.get_leave_request(int(action.target_resource_id))
            if (
                current.status == expected_status
                and current.acted_by == actor.id
                and current.acted_at is not None
                and current.acted_at >= decided_at - timedelta(seconds=2)
            ):
                receipt = current.model_dump(mode="json")
                receipt.pop("reason", None)
                if action.payload_json.get("requested_reason"):
                    receipt["reason_persisted"] = False
                return (
                    "succeeded",
                    receipt,
                    _format_success_message(action, receipt),
                )
            if current.status == "PENDING":
                return (
                    "failed",
                    None,
                    f"Action did not complete; request #{current.id} is still PENDING.",
                )
            if current.acted_by != actor.id or current.status != expected_status:
                return (
                    "failed",
                    None,
                    f"Request #{current.id} was transitioned to {current.status} by another user.",
                )
        except Exception:
            pass

    return (
        "outcome_unknown",
        None,
        "I could not verify whether this action completed. "
        f"Reference: action {action.id}. Please check your requests before retrying.",
    )


def confirm_agent_action(
    session_factory: sessionmaker[Session],
    raw_token: str,
    action_id: UUID,
    *,
    today_provider: Callable[[], date] = current_org_date,
    dispatch_hook: Callable[[AgentAction], None] | None = None,
) -> ActionConfirmResponse:
    """Reauthenticate caller, claim awaiting action once, execute via adapter, and audit."""
    now = _now_utc()
    correlation_id = uuid4()

    # Step 1 (Transaction 1): Authenticate, revalidate role/expiry, atomically claim single use.
    with session_factory() as session:
        with session.begin():
            actor = authenticate_actor(session, raw_token)
            existing = session.get(AgentAction, action_id)
            if existing is None or existing.owner_id != actor.id:
                raise LeaveFlowError(404, "ACTION_NOT_FOUND", "Action not found")

            convo = session.get(AgentConversation, existing.conversation_id)
            if convo is None or convo.owner_id != actor.id:
                raise LeaveFlowError(404, "ACTION_NOT_FOUND", "Action not found")
            workspace: AgentWorkspaceLiteral = convo.workspace  # type: ignore[assignment]

            if (
                actor.role != convo.owner_role_snapshot
                or actor.role not in WORKSPACE_ALLOWED_ROLES[workspace]
            ):
                expire_stale_pending_actions(
                    session,
                    conversation_id=convo.id,
                    actor=actor,
                    workspace=workspace,
                    correlation_id=correlation_id,
                    reason="role_changed",
                )
                raise LeaveFlowError(
                    403,
                    "ROLE_CHANGED",
                    "Your role changed after this preview was created. Please request a fresh preview.",
                )

            expected_digest = compute_preview_digest(
                owner_id=existing.owner_id,
                workspace=workspace,
                action_type=existing.action_type,
                target_resource_id=existing.target_resource_id,
                payload=existing.payload_json,
                observed_snapshot=existing.observed_snapshot_json,
            )
            if existing.preview_digest != expected_digest:
                record_audit_event(
                    session,
                    correlation_id=correlation_id,
                    conversation_id=convo.id,
                    action_id=existing.id,
                    actor_id=actor.id,
                    effective_role=actor.role,
                    workspace=workspace,
                    event_type="action_integrity_failed",
                    target_ref=f"{existing.target_resource_type}:{existing.target_resource_id}",
                    outcome="failed",
                )
                raise LeaveFlowError(
                    409,
                    "PREVIEW_DIGEST_MISMATCH",
                    "Stored action preview integrity check failed.",
                )

            if existing.status == "awaiting_confirmation" and existing.expires_at <= now:
                session.execute(
                    update(AgentAction)
                    .where(
                        AgentAction.id == action_id,
                        AgentAction.status == "awaiting_confirmation",
                    )
                    .values(status="expired", decided_at=now)
                )
                record_audit_event(
                    session,
                    correlation_id=correlation_id,
                    conversation_id=convo.id,
                    action_id=existing.id,
                    actor_id=actor.id,
                    effective_role=actor.role,
                    workspace=workspace,
                    event_type="action_expired",
                    target_ref=f"{existing.target_resource_type}:{existing.target_resource_id}",
                    outcome="expired",
                    detail={"reason": "ttl_elapsed"},
                )
                return ActionConfirmResponse(
                    action_id=existing.id,
                    status="expired",
                    message="This confirmation preview expired after 5 minutes. Please request a fresh preview.",
                    error=ErrorResponse(
                        code="PREVIEW_EXPIRED",
                        message="Confirmation preview expired before submission",
                    ),
                )

            claimed = session.scalar(
                update(AgentAction)
                .where(
                    AgentAction.id == action_id,
                    AgentAction.owner_id == actor.id,
                    AgentAction.status == "awaiting_confirmation",
                    AgentAction.expires_at > now,
                )
                .values(status="executing", decided_at=now)
                .returning(AgentAction)
            )
            if claimed is None:
                fresh = session.get(AgentAction, action_id)
                current_status = fresh.status if fresh is not None else existing.status
                record_audit_event(
                    session,
                    correlation_id=correlation_id,
                    conversation_id=convo.id,
                    action_id=existing.id,
                    actor_id=actor.id,
                    effective_role=actor.role,
                    workspace=workspace,
                    event_type="action_confirm_rejected",
                    target_ref=f"{existing.target_resource_type}:{existing.target_resource_id}",
                    outcome="conflict",
                    detail={"current_status": current_status},
                )
                raise LeaveFlowError(
                    409,
                    "ACTION_ALREADY_HANDLED",
                    f"Action cannot be confirmed in status '{current_status}'",
                )

            record_audit_event(
                session,
                correlation_id=correlation_id,
                conversation_id=convo.id,
                action_id=claimed.id,
                actor_id=actor.id,
                effective_role=actor.role,
                workspace=workspace,
                event_type="action_dispatch_started",
                target_ref=f"{claimed.target_resource_type}:{claimed.target_resource_id}",
                outcome="executing",
                detail={"idempotency_key": str(claimed.downstream_idempotency_key)},
            )
            actor_snapshot = actor
            action_snapshot = claimed

    # Step 2 (Transaction 2): Execute domain write in LeaveFlow under caller's token.
    adapter = LeaveFlowAdapter(
        session_factory=session_factory,
        raw_token=raw_token,
        today_provider=today_provider,
    )
    final_status = "failed"
    http_status: int | None = None
    receipt_data: dict[str, Any] | None = None
    error_obj: ErrorResponse | None = None
    message_text = ""

    try:
        http_status, receipt_data = _dispatch_action(adapter, action_snapshot)
        if dispatch_hook is not None:
            dispatch_hook(action_snapshot)
        final_status = "succeeded"
        message_text = _format_success_message(action_snapshot, receipt_data)
    except LeaveFlowError as exc:
        http_status = exc.status_code
        final_status = "failed"
        error_obj = ErrorResponse(code=exc.code, message=exc.message)
        message_text = exc.message
    except DispatchTimeoutError:
        http_status = 504
        final_status, receipt_data, message_text = _reconcile_post_dispatch_failure(
            adapter,
            action_snapshot,
            actor_snapshot,
            decided_at=action_snapshot.decided_at or now,
        )
        if final_status != "succeeded":
            error_obj = ErrorResponse(
                code="OUTCOME_UNKNOWN" if final_status == "outcome_unknown" else "DISPATCH_FAILED",
                message=message_text,
            )

    # Step 3 (Transaction 3): Persist final outcome, receipt, conversation context & audit event.
    with session_factory() as session:
        with session.begin():
            session.execute(
                update(AgentAction)
                .where(AgentAction.id == action_id)
                .values(
                    status=final_status,
                    http_status=http_status,
                    receipt_json=receipt_data,
                )
            )
            if final_status == "succeeded" and receipt_data and "id" in receipt_data:
                convo = session.get(AgentConversation, action_snapshot.conversation_id)
                if convo is not None:
                    ctx = dict(convo.context_json or {})
                    if workspace == "manager":
                        ctx["last_team_request_id"] = int(receipt_data["id"])
                    else:
                        ctx["last_request_id"] = int(receipt_data["id"])
                    convo.context_json = ctx
                    convo.updated_at = _now_utc()

            record_audit_event(
                session,
                correlation_id=correlation_id,
                conversation_id=action_snapshot.conversation_id,
                action_id=action_id,
                actor_id=actor_snapshot.id,
                effective_role=actor_snapshot.role,
                workspace=workspace,
                event_type=f"action_{final_status}",
                target_ref=(
                    f"leave_request:{receipt_data['id']}"
                    if receipt_data and "id" in receipt_data
                    else f"{action_snapshot.target_resource_type}:{action_snapshot.target_resource_id}"
                ),
                outcome=final_status,
                detail={"http_status": http_status}
                | ({"error_code": error_obj.code} if error_obj else {}),
            )

    return ActionConfirmResponse(
        action_id=action_id,
        status=final_status,  # type: ignore[arg-type]
        message=message_text,
        receipt=receipt_data,
        error=error_obj,
    )
