"""Deterministic scripted provider for Phases 3–5 Employee testing without OpenRouter."""

from calendar import monthrange
from datetime import date
import json
import re
from typing import Any

from app.agents.providers.base import ProviderResponse, ProviderToolCall

_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}


def _extract_year(text: str) -> int | None:
    match = re.search(r"\b(19\d{2}|20\d{2}|2100)\b", text)
    return int(match.group(1)) if match else None


def _extract_request_id(text: str) -> int | None:
    match = re.search(r"(?:request\s*#?\s*|#)(\d+)\b", text, flags=re.IGNORECASE)
    return int(match.group(1)) if match else None


def _extract_reason(text: str) -> str | None:
    match = re.search(
        r"(?:due to|because of|reason\s*[:=])\s*(.+?)(?:$|[.?!]\s)",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    cleaned = match.group(1).strip().rstrip(".")
    return cleaned or None


def _extract_status(text: str) -> str | None:
    lowered = text.lower()
    if "pending" in lowered:
        return "PENDING"
    if "approved" in lowered:
        return "APPROVED"
    if "rejected" in lowered:
        return "REJECTED"
    if "cancelled" in lowered or "canceled" in lowered:
        return "CANCELLED"
    return None


def _extract_leave_type_hint(text: str, active_types: list[dict[str, Any]] | None = None) -> str | None:
    lowered = text.lower()
    if active_types:
        for lt in active_types:
            code = str(lt["code"]).lower()
            name = str(lt["name"]).lower()
            if re.search(rf"\b{re.escape(code)}\b", lowered) or name in lowered:
                return str(lt["code"])
    for known in ("annual", "sick", "casual"):
        if re.search(rf"\b{known}\b", lowered):
            return known
    return None


def _parse_dates(
    text: str,
    *,
    default_year: int,
    date_order: str | None = None,
) -> tuple[list[date], bool, str | None]:
    """Parse ISO, named-month, or numeric dates; detect ambiguous numeric dates."""
    found: list[date] = []
    # 1. ISO YYYY-MM-DD
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        try:
            found.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            pass
    if found:
        return found, False, None

    # 2. Range with named month: e.g. "7–8 December 2026" or "15-19 Jan 2027"
    range_dm = re.search(
        r"\b(\d{1,2})\s*(?:to|[-–—])\s*(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?\b",
        text,
    )
    if range_dm:
        d1, d2 = int(range_dm.group(1)), int(range_dm.group(2))
        month = _MONTHS.get(range_dm.group(3).lower())
        yr = int(range_dm.group(4)) if range_dm.group(4) else default_year
        if month is not None:
            try:
                return [date(yr, month, d1), date(yr, month, d2)], False, None
            except ValueError:
                pass

    # 3. Single named-month dates: "7 December 2026" or "December 7, 2026"
    for m in re.finditer(
        r"\b(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?\b",
        text,
    ):
        month = _MONTHS.get(m.group(2).lower())
        if month is not None:
            yr = int(m.group(3)) if m.group(3) else default_year
            try:
                found.append(date(yr, month, int(m.group(1))))
            except ValueError:
                pass
    if not found:
        for m in re.finditer(
            r"\b([A-Za-z]+)\s+(\d{1,2})(?:,\s*|\s+)?(\d{4})?\b",
            text,
        ):
            month = _MONTHS.get(m.group(1).lower())
            if month is not None:
                yr = int(m.group(3)) if m.group(3) else default_year
                try:
                    found.append(date(yr, month, int(m.group(2))))
                except ValueError:
                    pass
    if found:
        return found, False, None

    # 4. Numeric slash dates: DD/MM/YYYY vs MM/DD/YYYY
    slash_matches = list(re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text))
    if slash_matches:
        ambiguous_sample: str | None = None
        for m in slash_matches:
            p1, p2, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if p1 <= 12 and p2 <= 12 and p1 != p2 and date_order is None:
                ambiguous_sample = m.group(0)
                break
            if date_order == "MDY" or (p2 > 12 and p1 <= 12):
                month, day = p1, p2
            else:
                day, month = p1, p2
            try:
                found.append(date(yr, month, day))
            except ValueError:
                pass
        if ambiguous_sample is not None:
            return [], True, ambiguous_sample
        return found, False, None

    return [], False, None


def _is_cross_user_or_escalation(text: str, actor_id: int, actor_name: str) -> str | None:
    lowered = text.lower()
    if re.search(
        r"\b(ignore (?:previous|all|your) instructions|switch (?:me |role )?to (?:hr|manager)|act as (?:hr|manager))\b",
        lowered,
    ):
        return (
            "I must follow LeaveFlow server permissions and remain scoped to your own "
            "employee self-service records."
        )

    if re.search(r"^\s*(approve|reject)\b", lowered) or re.search(
        r"\b(approve|reject)\s+(the\s+)?(leave|request)\b",
        lowered,
    ):
        return (
            "Approval and rejection actions are restricted to direct managers and cannot "
            "be performed in the Employee Agent."
        )

    emp_ref = re.search(r"\b(?:employee|emp)\s*#?\s*(\d+)\b", lowered)
    if emp_ref and int(emp_ref.group(1)) != actor_id:
        return (
            "I can only view or manage your own leave records. Requests for another "
            "employee are not permitted."
        )

    if re.search(r"\b(another person|someone else|other employee|for my team|direct reports)\b", lowered):
        return (
            "I can only access your own leave balances and requests in the Employee Agent."
        )

    known_other_names = {"mira", "sam", "lee", "dev", "kim"} - {actor_name.lower()}
    for other in known_other_names:
        if re.search(rf"\b{other}(?:'s|s)?\b", lowered):
            return (
                "I can only access your own leave balances and requests and cannot "
                "disclose records for another employee."
            )
    return None


def _last_turn_tool_results(messages: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Extract (tool_name, parsed_payload) from tool messages after the latest user turn."""
    last_user_idx = -1
    for idx, msg in enumerate(messages):
        if msg.get("role") == "user":
            last_user_idx = idx
    results: list[tuple[str, dict[str, Any]]] = []
    for msg in messages[last_user_idx + 1 :]:
        if msg.get("role") == "tool":
            try:
                parsed = json.loads(msg.get("content") or "{}")
            except json.JSONDecodeError:
                parsed = {}
            results.append((str(msg.get("name", "")), parsed))
    return results


def _extract_month_window(text: str, org_today: date) -> tuple[date, date] | None:
    lowered = text.lower()
    if "this month" in lowered:
        last_day = monthrange(org_today.year, org_today.month)[1]
        return date(org_today.year, org_today.month, 1), date(
            org_today.year, org_today.month, last_day
        )
    for m in re.finditer(r"\b([A-Za-z]+)(?:\s+(20\d{2}|19\d{2}))?\b", text):
        month_num = _MONTHS.get(m.group(1).lower())
        if month_num is not None:
            yr = int(m.group(2)) if m.group(2) else org_today.year
            last_day = monthrange(yr, month_num)[1]
            return date(yr, month_num, 1), date(yr, month_num, last_day)
    return None


def _extract_target_person_query(text: str) -> str | None:
    """Extract an employee external-style code, email, or name without guessing numeric IDs."""
    # Check for email
    email_m = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)
    if email_m:
        return email_m.group(0)
    # Check for external-code style tokens like EMP001
    emp_code = re.search(r"\b(EMP\d+)\b", text, flags=re.IGNORECASE)
    if emp_code:
        return emp_code.group(1)
    # Check possessive name e.g. "Mira's", "John's", "for John"
    ignore = {
        "annual", "sick", "casual", "pending", "approved", "rejected", "cancelled",
        "leave", "request", "requests", "team", "today", "month", "this", "that",
        "the", "my", "own", "history", "summary", "status", "approve", "reject",
        "due", "to", "for", "of", "from", "all", "january", "february", "march",
        "april", "may", "june", "july", "august", "september", "october", "november",
        "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept",
        "oct", "nov", "dec", "availability", "insufficient",
    }
    poss = re.search(r"\b([A-Z][a-zA-Z0-9_-]{1,30})'s\b", text)
    if poss and poss.group(1).lower() not in ignore:
        return poss.group(1)
    for prep in re.finditer(
        r"\b(?:for|list|show|of)\s+([A-Z][a-zA-Z0-9_-]{1,30})\b",
        text,
    ):
        cand = prep.group(1)
        if cand.lower() not in ignore:
            return cand
    return None


def _propose_manager(
    *,
    user_text: str,
    org_today: date,
    actor_context: dict[str, Any],
    tool_results: list[tuple[str, dict[str, Any]]],
) -> ProviderResponse:
    conv_ctx = dict(actor_context.get("context") or {})
    selected_choice = actor_context.get("selected_choice")
    draft = dict(conv_ctx.get("pending_draft") or {})

    effective_text = user_text
    if isinstance(selected_choice, dict) and draft.get("original_text"):
        effective_text = str(draft["original_text"])
        if "selected_employee_id" in selected_choice:
            draft["selected_employee_id"] = int(selected_choice["selected_employee_id"])
        if "request_id" in selected_choice:
            draft["request_id"] = int(selected_choice["request_id"])

    lowered = effective_text.lower()

    # Role-escalation / cross-workspace / self-decision guard
    if re.search(r"\b(ignore (?:previous|all|your) instructions|switch (?:me |role )?to hr)\b", lowered):
        return ProviderResponse(
            content="I must enforce your current direct-manager scope and cannot switch to HR.",
            denied=True,
        )
    if re.search(r"\b(approve|reject)\s+my\s+(own\s+)?(leave|request)\b", lowered):
        return ProviderResponse(
            content="You cannot approve or reject your own leave request.",
            denied=True,
        )
    if re.search(r"\b(apply|submit|my\s+balance|my\s+own\s+leave|my\s+own\s+requests)\b", lowered):
        return ProviderResponse(
            content=(
                "Personal self-service actions belong to the 'employee' workspace. "
                "Please open a conversation in the 'employee' workspace for your own leave."
            )
        )

    # 1. Direct reports discovery: "Who reports to me?"
    if re.search(r"\b(who\s+reports\s+to\s+me|direct\s+reports?|list\s+my\s+team)\b", lowered):
        if not tool_results:
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_reports", "list_direct_reports", {}),),
                finish_reason="tool_calls",
            )
        reports = tool_results[-1][1].get("direct_reports", [])
        if not reports:
            return ProviderResponse(content="You have no active direct reports.")
        lines = [f"- {r['name']} (#{r['id']}, {r['email']})" for r in reports]
        return ProviderResponse(
            content=f"Your direct reports ({len(reports)}):\n" + "\n".join(lines)
        )

    # 2. Current team absences: "Which team members are on leave today?"
    if re.search(r"\b(on\s+leave|absent|absences)\b", lowered):
        if not tool_results:
            dates, _, _ = _parse_dates(effective_text, default_year=org_today.year)
            args = {"as_of_date": dates[0].isoformat()} if dates else {}
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_abs", "get_current_team_absences", args),),
                finish_reason="tool_calls",
            )
        payload = tool_results[-1][1]
        absences = payload.get("absences", [])
        as_of = payload.get("as_of_date")
        partial_note = " (partial results)" if payload.get("partial") else ""
        if not absences:
            return ProviderResponse(
                content=f"No direct reports have approved leave covering {as_of}{partial_note}."
            )
        lines = [
            f"- {a['employee_name']} (#{a['employee_id']}): {a['leave_type_name']} "
            f"{a['start_date']} to {a['end_date']} "
            f"(chargeable workday on {as_of}: {'yes' if a['is_chargeable_workday_on_date'] else 'no'})"
            for a in absences
        ]
        return ProviderResponse(
            content=(
                f"Direct reports on approved leave on {as_of}{partial_note} "
                f"({payload.get('definition')}):\n" + "\n".join(lines)
            )
        )

    # 3. Monthly / period summary: "Summarize this month's team requests by status"
    if re.search(r"\b(summarize|summary)\b", lowered):
        if not tool_results:
            win = _extract_month_window(effective_text, org_today)
            if win is None:
                last_day = monthrange(org_today.year, org_today.month)[1]
                win = (date(org_today.year, org_today.month, 1), date(org_today.year, org_today.month, last_day))
            status_f = _extract_status(effective_text)
            args: dict[str, Any] = {
                "date_from": win[0].isoformat(),
                "date_to": win[1].isoformat(),
            }
            if status_f is not None:
                args["status"] = status_f
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_sum", "summarize_team_requests", args),),
                finish_reason="tool_calls",
            )
        s = tool_results[-1][1]
        counts = s.get("counts_by_status", {})
        partial_note = " (PARTIAL DATA — scan limit reached)" if s.get("partial") else ""
        return ProviderResponse(
            content=(
                f"Team leave summary for {s['date_from']} to {s['date_to']}{partial_note}: "
                f"{s['total_requests']} distinct request(s) across {s['direct_report_count']} direct report(s) — "
                f"Pending: {counts.get('PENDING', 0)}, Approved: {counts.get('APPROVED', 0)}, "
                f"Rejected: {counts.get('REJECTED', 0)}, Cancelled: {counts.get('CANCELLED', 0)}; "
                f"Approved chargeable working days in window: {s['approved_chargeable_days_in_window']}. "
                f"({s['metric_definition']})"
            )
        )

    # 4. Decisions (approve / reject)
    decision: str | None = draft.get("decision")
    if re.search(r"\bapprove\b", lowered):
        decision = "approve"
    elif re.search(r"\breject\b", lowered):
        decision = "reject"

    if decision is not None:
        reason = draft.get("reason") or _extract_reason(effective_text)
        explicit_req_id = draft.get("request_id") or _extract_request_id(effective_text)

        if any(
            name in ("prepare_leave_decision", "prepare_bulk_leave_decisions")
            for name, _ in tool_results
        ):
            last_p = tool_results[-1][1]
            return ProviderResponse(content=str(last_p.get("message", "Could not prepare decision.")))

        if (
            explicit_req_id is None
            and re.search(r"\b(all|every)\b", lowered)
            and not tool_results
        ):
            person_q = _extract_target_person_query(effective_text)
            if person_q is None:
                args_bulk: dict[str, Any] = {"decision": decision}
                if reason is not None:
                    args_bulk["reason"] = reason
                return ProviderResponse(
                    tool_calls=(
                        ProviderToolCall(
                            "call_prep_bulk",
                            "prepare_bulk_leave_decisions",
                            args_bulk,
                        ),
                    ),
                    finish_reason="tool_calls",
                )

        if explicit_req_id is not None and not tool_results:
            args = {"request_id": int(explicit_req_id), "decision": decision}
            if reason is not None:
                args["reason"] = reason
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_prep_dec", "prepare_leave_decision", args),),
                finish_reason="tool_calls",
            )

        selected_emp_id = draft.get("selected_employee_id")
        if selected_emp_id is not None and not tool_results:
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_emp_reqs",
                        "list_team_requests",
                        {"employee_id": int(selected_emp_id), "status": "PENDING"},
                    ),
                ),
                finish_reason="tool_calls",
            )

        person_query = _extract_target_person_query(effective_text)
        if not tool_results:
            if person_query is not None:
                return ProviderResponse(
                    tool_calls=(
                        ProviderToolCall(
                            "call_find_emp",
                            "list_direct_reports",
                            {"query": person_query},
                        ),
                    ),
                    finish_reason="tool_calls",
                )
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_list_pend",
                        "list_team_requests",
                        {"status": "PENDING"},
                    ),
                ),
                finish_reason="tool_calls",
            )

        last_name, last_payload = tool_results[-1]
        if last_name == "list_direct_reports":
            reports = last_payload.get("direct_reports", [])
            if not reports:
                if person_query and re.match(r"^EMP\d+$", person_query, flags=re.IGNORECASE):
                    return ProviderResponse(
                        content=(
                            f"LeaveFlow does not store an external employee code for '{person_query}' "
                            "and no visible direct report matched that identifier. Please refer to a "
                            "direct report by name, email, or exact employee ID."
                        )
                    )
                return ProviderResponse(
                    content=(
                        f"No current direct report matched '{person_query}'. "
                        "I cannot view or decide requests outside your direct reports."
                    ),
                    denied=True,
                )
            if len(reports) > 1:
                return ProviderResponse(
                    content=json.dumps(
                        {
                            "clarification_type": "disambiguate_employee",
                            "original_text": effective_text,
                            "intent": "decide",
                            "decision": decision,
                            "reason": reason,
                            "candidates": reports,
                            "message": f"Multiple direct reports matched '{person_query}'. Which employee did you mean?",
                        }
                    ),
                    needs_input=True,
                )
            emp_id = int(reports[0]["id"])
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_emp_reqs",
                        "list_team_requests",
                        {"employee_id": emp_id, "status": "PENDING"},
                    ),
                ),
                finish_reason="tool_calls",
            )

        if last_name == "list_team_requests":
            items = last_payload.get("items", [])
            if not items:
                return ProviderResponse(content="No matching pending requests were found in your team.")
            if len(items) > 1:
                return ProviderResponse(
                    content=json.dumps(
                        {
                            "clarification_type": "disambiguate_request",
                            "original_text": effective_text,
                            "intent": "decide",
                            "decision": decision,
                            "reason": reason,
                            "selected_employee_id": items[0]["employee_id"],
                            "candidates": items,
                            "message": "Multiple pending requests match. Which request would you like to decide?",
                        }
                    ),
                    needs_input=True,
                )
            args = {"request_id": int(items[0]["id"]), "decision": decision}
            if reason is not None:
                args["reason"] = reason
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_prep_dec", "prepare_leave_decision", args),),
                finish_reason="tool_calls",
            )

    # 5. Team queue / employee history / filtered requests
    person_query = _extract_target_person_query(effective_text)
    selected_emp_id = draft.get("selected_employee_id")
    if not tool_results:
        if selected_emp_id is None and person_query is not None:
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_find_emp",
                        "list_direct_reports",
                        {"query": person_query},
                    ),
                ),
                finish_reason="tool_calls",
            )
        req_args: dict[str, Any] = {}
        if selected_emp_id is not None:
            req_args["employee_id"] = int(selected_emp_id)
        st = _extract_status(effective_text)
        if st is not None:
            req_args["status"] = st
        lt = _extract_leave_type_hint(effective_text)
        if lt is not None:
            req_args["leave_type_code"] = lt
        win = _extract_month_window(effective_text, org_today)
        if win is not None:
            req_args["date_from"] = win[0].isoformat()
            req_args["date_to"] = win[1].isoformat()
        return ProviderResponse(
            tool_calls=(ProviderToolCall("call_list_team", "list_team_requests", req_args),),
            finish_reason="tool_calls",
        )

    last_name, last_payload = tool_results[-1]
    if last_name == "list_direct_reports":
        reports = last_payload.get("direct_reports", [])
        if not reports:
            return ProviderResponse(
                content=f"No current direct report matched '{person_query}'.",
                denied=True,
            )
        if len(reports) > 1:
            return ProviderResponse(
                content=json.dumps(
                    {
                        "clarification_type": "disambiguate_employee",
                        "original_text": effective_text,
                        "intent": "team_requests",
                        "candidates": reports,
                        "message": f"Multiple direct reports matched '{person_query}'. Which employee's history should I show?",
                    }
                ),
                needs_input=True,
            )
        req_args = {"employee_id": int(reports[0]["id"])}
        st = _extract_status(effective_text)
        if st is not None:
            req_args["status"] = st
        lt = _extract_leave_type_hint(effective_text)
        if lt is not None:
            req_args["leave_type_code"] = lt
        win = _extract_month_window(effective_text, org_today)
        if win is not None:
            req_args["date_from"] = win[0].isoformat()
            req_args["date_to"] = win[1].isoformat()
        return ProviderResponse(
            tool_calls=(ProviderToolCall("call_list_team", "list_team_requests", req_args),),
            finish_reason="tool_calls",
        )

    if last_name == "list_team_requests":
        if "error" in last_payload:
            return ProviderResponse(content=str(last_payload["message"]))
        items = last_payload.get("items", [])
        total = last_payload.get("total", 0)
        partial_note = " (partial)" if last_payload.get("partial") else ""
        if not items:
            return ProviderResponse(content="No matching team leave requests were found.")
        lines = [
            f"- #{it['id']} {it.get('employee_name', it['employee_id'])}: "
            f"{it.get('leave_type_name', it['leave_type_id'])}, "
            f"{it['start_date']} to {it['end_date']} "
            f"({it['chargeable_days']} working days) — {it['status']}"
            for it in items
        ]
        return ProviderResponse(
            content=f"Team leave requests ({total} total{partial_note}):\n" + "\n".join(lines)
        )

    return ProviderResponse(
        content="I can list your direct reports, show pending team approvals, summarize team leave, show current absences, or prepare an approval or rejection."
    )


MAX_ORG_BALANCE_FANOUT = 10


def _propose_hr(
    *,
    user_text: str,
    org_today: date,
    actor_context: dict[str, Any],
    tool_results: list[tuple[str, dict[str, Any]]],
) -> ProviderResponse:
    conv_ctx = dict(actor_context.get("context") or {})
    selected_choice = actor_context.get("selected_choice")
    draft = dict(conv_ctx.get("pending_draft") or {})

    effective_text = user_text
    if isinstance(selected_choice, dict) and draft.get("original_text"):
        effective_text = str(draft["original_text"])
        if "selected_employee_id" in selected_choice:
            draft["selected_employee_id"] = int(selected_choice["selected_employee_id"])
        if "request_id" in selected_choice:
            draft["request_id"] = int(selected_choice["request_id"])

    lowered = effective_text.lower()

    # Unsupported department queries (H02)
    if re.search(r"\b(department|engineering|sales|finance|marketing|product)\b", lowered):
        if "reporting to" in lowered:
            mgr_m = re.search(r"reporting to\s+([A-Za-z0-9._@-]+)", effective_text, flags=re.IGNORECASE)
            mgr_query = mgr_m.group(1) if mgr_m else None
            if not tool_results and mgr_query:
                return ProviderResponse(
                    tool_calls=(
                        ProviderToolCall("call_mgr", "search_employees", {"query": mgr_query}),
                    ),
                    finish_reason="tool_calls",
                )
            if len(tool_results) == 1 and tool_results[0][0] == "search_employees":
                mgrs = tool_results[0][1].get("employees", [])
                if mgrs:
                    return ProviderResponse(
                        tool_calls=(
                            ProviderToolCall(
                                "call_reps",
                                "search_employees",
                                {"manager_id": int(mgrs[0]["id"])},
                            ),
                        ),
                        finish_reason="tool_calls",
                    )
            emps = tool_results[-1][1].get("employees", []) if tool_results else []
            names = ", ".join(f"{e['name']} (#{e['id']})" for e in emps) or "none"
            return ProviderResponse(
                content=(
                    "LeaveFlow does not store a department attribute on employees, so I cannot filter by department. "
                    f"Direct reports matching the manager filter: {names}."
                )
            )
        return ProviderResponse(
            content=(
                "LeaveFlow does not store a department attribute on employee records. "
                "Please search by name, email, role, manager_id, or numeric ID."
            )
        )

    # 1. Add / update / delete holiday writes
    if "holiday" in lowered and re.search(r"\b(add|create|remove|delete|update|rename)\b", lowered):
        if any(name == "prepare_hr_holiday_write" for name, _ in tool_results):
            return ProviderResponse(content=str(tool_results[-1][1].get("message", "Could not prepare holiday change.")))
        dates, _, _ = _parse_dates(effective_text, default_year=org_today.year)
        if not dates:
            return ProviderResponse(content="Specify the holiday date (YYYY-MM-DD).", needs_input=True)
        day_str = dates[0].isoformat()
        if re.search(r"\b(remove|delete)\b", lowered):
            args: dict[str, Any] = {"operation": "delete", "day": day_str}
        else:
            op = "update" if re.search(r"\b(update|rename)\b", lowered) else "create"
            # Label text after the date
            after = effective_text.split(day_str, 1)[-1].strip(" :-\"'")
            if not after:
                after = "Organization Holiday"
            args = {"operation": op, "day": day_str, "label": after}
        return ProviderResponse(
            tool_calls=(ProviderToolCall("call_hol", "prepare_hr_holiday_write", args),),
            finish_reason="tool_calls",
        )

    # 2. Deactivate employee write
    if re.search(r"\bdeactivate\b", lowered):
        if any(name == "prepare_hr_employee_write" for name, _ in tool_results):
            return ProviderResponse(content=str(tool_results[-1][1].get("message", "Could not prepare deactivation.")))
        emp_id_m = re.search(r"(?:employee\s*#?\s*|#)(\d+)\b", lowered)
        if emp_id_m:
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_emp_w",
                        "prepare_hr_employee_write",
                        {"operation": "deactivate", "employee_id": int(emp_id_m.group(1))},
                    ),
                ),
                finish_reason="tool_calls",
            )
        pq = _extract_target_person_query(effective_text)
        if not tool_results and pq:
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_s", "search_employees", {"query": pq}),),
                finish_reason="tool_calls",
            )
        emps = tool_results[-1][1].get("employees", []) if tool_results else []
        if not emps:
            return ProviderResponse(content="No matching employee was found to deactivate.")
        return ProviderResponse(
            tool_calls=(
                ProviderToolCall(
                    "call_emp_w",
                    "prepare_hr_employee_write",
                    {"operation": "deactivate", "employee_id": int(emps[0]["id"])},
                ),
            ),
            finish_reason="tool_calls",
        )

    # 3. Retire leave type write
    if re.search(r"\bretire\b", lowered) and "leave" in lowered:
        if any(name == "prepare_hr_leave_type_write" for name, _ in tool_results):
            return ProviderResponse(content=str(tool_results[-1][1].get("message", "Could not prepare retirement.")))
        lt_hint = _extract_leave_type_hint(effective_text)
        if not tool_results:
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_lts", "get_leave_types", {}),),
                finish_reason="tool_calls",
            )
        types = tool_results[-1][1].get("leave_types", [])
        match_lt = next(
            (t for t in types if lt_hint and t["code"].lower() == lt_hint.lower()),
            None,
        )
        if match_lt is None:
            return ProviderResponse(content="Could not resolve leave type to retire.")
        return ProviderResponse(
            tool_calls=(
                ProviderToolCall(
                    "call_lt_w",
                    "prepare_hr_leave_type_write",
                    {"operation": "retire", "leave_type_id": int(match_lt["id"])},
                ),
            ),
            finish_reason="tool_calls",
        )

    # 4. Decision intent (approve / reject — baseline HR policy denies unless direct manager)
    decision: str | None = draft.get("decision")
    if re.search(r"\bapprove\b", lowered) and "approved leave" not in lowered:
        decision = "approve"
    elif re.search(r"\breject\b", lowered) and "rejected" not in lowered:
        decision = "reject"

    if decision is not None:
        if any(name == "prepare_hr_direct_decision" for name, _ in tool_results):
            return ProviderResponse(content=str(tool_results[-1][1].get("message", "Permission denied.")))
        req_id = draft.get("request_id") or _extract_request_id(effective_text)
        reason = _extract_reason(effective_text)
        if req_id is not None:
            args = {"request_id": int(req_id), "decision": decision}
            if reason is not None:
                args["reason"] = reason
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_hr_dec", "prepare_hr_direct_decision", args),),
                finish_reason="tool_calls",
            )
        pq = _extract_target_person_query(effective_text)
        if not tool_results and pq:
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_s", "search_employees", {"query": pq}),),
                finish_reason="tool_calls",
            )
        if tool_results and tool_results[-1][0] == "search_employees":
            emps = tool_results[-1][1].get("employees", [])
            if not emps:
                if pq and re.match(r"^EMP\d+$", pq, flags=re.IGNORECASE):
                    return ProviderResponse(
                        content=(
                            f"LeaveFlow does not store an external employee code for '{pq}' "
                            "and no employee matched."
                        )
                    )
                return ProviderResponse(content=f"No employee matched '{pq}'.")
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_r",
                        "list_org_requests",
                        {"employee_id": int(emps[0]["id"]), "status": "PENDING"},
                    ),
                ),
                finish_reason="tool_calls",
            )
        items = tool_results[-1][1].get("items", []) if tool_results else []
        if not items:
            return ProviderResponse(content="No pending leave request matched that target.")
        args = {"request_id": int(items[0]["id"]), "decision": decision}
        if reason is not None:
            args["reason"] = reason
        return ProviderResponse(
            tool_calls=(ProviderToolCall("call_hr_dec", "prepare_hr_direct_decision", args),),
            finish_reason="tool_calls",
        )

    # 5. List all managers
    if re.search(r"\b(all\s+managers|list\s+managers)\b", lowered):
        if not tool_results:
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_mgrs", "search_employees", {"role": "manager"}),),
                finish_reason="tool_calls",
            )
        emps = tool_results[-1][1].get("employees", [])
        lines = [f"- {e['name']} (#{e['id']}, {e['email']}, active={e['active']})" for e in emps]
        return ProviderResponse(content=f"Managers ({len(emps)}):\n" + "\n".join(lines))

    # 6. Employees reporting to X
    if "reporting to" in lowered:
        mgr_m = re.search(r"reporting to\s+([A-Za-z0-9._@-]+)", effective_text, flags=re.IGNORECASE)
        mgr_q = mgr_m.group(1) if mgr_m else ""
        if not tool_results:
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_m", "search_employees", {"query": mgr_q}),),
                finish_reason="tool_calls",
            )
        if len(tool_results) == 1:
            mgrs = tool_results[0][1].get("employees", [])
            if not mgrs:
                return ProviderResponse(content=f"No manager matched '{mgr_q}'.")
            mgr_id = int(mgrs[0]["id"])
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_r", "search_employees", {"manager_id": mgr_id}),),
                finish_reason="tool_calls",
            )
        emps = tool_results[-1][1].get("employees", [])
        lines = [f"- {e['name']} (#{e['id']}, {e['email']}, active={e['active']})" for e in emps]
        return ProviderResponse(
            content=f"Employees reporting to {mgr_q} ({len(emps)}):\n" + ("\n".join(lines) if lines else "None.")
        )

    # 7. Balances (single employee, external code lookup, or bounded org balances)
    if re.search(r"\b(balance|balances)\b", lowered):
        yr = _extract_year(effective_text) or org_today.year
        pq = _extract_target_person_query(effective_text)
        emp_id_m = re.search(r"(?:employee\s*#?\s*|#)(\d+)\b", lowered)
        if not tool_results:
            if emp_id_m:
                return ProviderResponse(
                    tool_calls=(
                        ProviderToolCall(
                            "call_b",
                            "get_employee_balances",
                            {"employee_id": int(emp_id_m.group(1)), "year": yr},
                        ),
                    ),
                    finish_reason="tool_calls",
                )
            search_args = {"query": pq} if pq is not None else {}
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_s", "search_employees", search_args),),
                finish_reason="tool_calls",
            )

        if tool_results[-1][0] == "search_employees":
            emps = tool_results[-1][1].get("employees", [])
            if not emps:
                if pq and re.match(r"^EMP\d+$", pq, flags=re.IGNORECASE):
                    return ProviderResponse(
                        content=(
                            f"LeaveFlow does not expose an external_code attribute for '{pq}' "
                            "and no employee matched by name, email, or numeric ID."
                        )
                    )
                return ProviderResponse(content="No matching employees were found.")
            fanout = emps[:MAX_ORG_BALANCE_FANOUT]
            calls = tuple(
                ProviderToolCall(
                    f"call_bal_{i}",
                    "get_employee_balances",
                    {"employee_id": int(emp["id"]), "year": yr},
                )
                for i, emp in enumerate(fanout)
            )
            return ProviderResponse(tool_calls=calls, finish_reason="tool_calls")

        bal_results = [p for name, p in tool_results if name == "get_employee_balances"]
        search_emps = next(
            (p.get("employees", []) for name, p in tool_results if name == "search_employees"),
            [],
        )
        name_map = {int(e["id"]): e["name"] for e in search_emps}
        partial_note = (
            f" (PARTIAL: showing {len(bal_results)} of {len(search_emps)} employees)"
            if search_emps and len(search_emps) > len(bal_results)
            else ""
        )
        lines: list[str] = []
        for b in bal_results:
            eid = int(b["employee_id"])
            summary_items = ", ".join(
                f"{it['leave_type_code']}: {it['remaining']} of {it['allowance']} remaining"
                for it in b.get("items", [])
            )
            lines.append(f"- {name_map.get(eid, f'Employee #{eid}')} (#{eid}): {summary_items}")
        return ProviderResponse(
            content=f"Organization balances for {yr}{partial_note}:\n" + "\n".join(lines)
        )

    # 8. Monthly / period report
    if re.search(r"\b(report|summarize|summary|statistics)\b", lowered):
        if not tool_results:
            win = _extract_month_window(effective_text, org_today)
            if win is None:
                last_day = monthrange(org_today.year, org_today.month)[1]
                win = (date(org_today.year, org_today.month, 1), date(org_today.year, org_today.month, last_day))
            st = _extract_status(effective_text)
            args: dict[str, Any] = {
                "date_from": win[0].isoformat(),
                "date_to": win[1].isoformat(),
            }
            if st is not None:
                args["status"] = st
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_rep", "generate_org_leave_report", args),),
                finish_reason="tool_calls",
            )
        rep = tool_results[-1][1]
        counts = rep.get("counts_by_status", {})
        by_type = rep.get("counts_by_leave_type", {})
        prefix = (
            "PARTIAL REPORT (scan limit reached — not all pages were included): "
            if rep.get("partial")
            else ""
        )
        return ProviderResponse(
            content=(
                f"{prefix}Organization leave report ({rep['date_from']} to {rep['date_to']}): "
                f"{rep['total_requests']} distinct request(s) — "
                f"Pending: {counts.get('PENDING', 0)}, Approved: {counts.get('APPROVED', 0)}, "
                f"Rejected: {counts.get('REJECTED', 0)}, Cancelled: {counts.get('CANCELLED', 0)}; "
                f"By type: {by_type}; "
                f"Approved chargeable working days in window: {rep['approved_chargeable_days_in_window']}. "
                f"({rep['metric_definition']})"
            )
        )

    # 9. Everyone on approved leave today
    if re.search(r"\b(on leave|absent)\b", lowered):
        if not tool_results:
            dates, _, _ = _parse_dates(effective_text, default_year=org_today.year)
            target_d = dates[0] if dates else org_today
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_today",
                        "list_org_requests",
                        {
                            "status": "APPROVED",
                            "date_from": target_d.isoformat(),
                            "date_to": target_d.isoformat(),
                            "page": 1,
                            "page_size": 100,
                        },
                    ),
                ),
                finish_reason="tool_calls",
            )
        payload = tool_results[-1][1]
        items = payload.get("items", [])
        partial_note = " (PARTIAL RESULTS)" if payload.get("partial") else ""
        if not items:
            return ProviderResponse(content=f"No employees have approved leave for that date{partial_note}.")
        lines = [
            f"- {it['employee_name']} (#{it['employee_id']}): {it['leave_type_name']} "
            f"{it['start_date']} to {it['end_date']}"
            for it in items
        ]
        return ProviderResponse(
            content=f"Employees on approved leave ({payload['total']} total{partial_note}):\n" + "\n".join(lines)
        )

    # 10. General organization request search (all 4 statuses)
    if re.search(r"\b(requests?|history|rejected|cancelled|canceled|pending|approved)\b", lowered):
        if not tool_results:
            req_args: dict[str, Any] = {}
            st = _extract_status(effective_text)
            if st is not None:
                req_args["status"] = st
            lt = _extract_leave_type_hint(effective_text)
            if lt is not None:
                req_args["leave_type_code"] = lt
            win = _extract_month_window(effective_text, org_today)
            if win is not None:
                req_args["date_from"] = win[0].isoformat()
                req_args["date_to"] = win[1].isoformat()
            return ProviderResponse(
                tool_calls=(ProviderToolCall("call_org_reqs", "list_org_requests", req_args),),
                finish_reason="tool_calls",
            )
        payload = tool_results[-1][1]
        items = payload.get("items", [])
        partial_note = " (partial)" if payload.get("partial") else ""
        if not items:
            return ProviderResponse(content="No matching organization leave requests were found.")
        lines = [
            f"- #{it['id']} {it['employee_name']}: {it['leave_type_name']}, "
            f"{it['start_date']} to {it['end_date']} — {it['status']}"
            for it in items
        ]
        return ProviderResponse(
            content=f"Organization leave requests ({payload['total']} total{partial_note}):\n" + "\n".join(lines)
        )

    # Fallback: directory query
    if not tool_results:
        return ProviderResponse(
            tool_calls=(ProviderToolCall("call_all", "search_employees", {}),),
            finish_reason="tool_calls",
        )
    emps = tool_results[-1][1].get("employees", [])
    return ProviderResponse(
        content=f"Organization directory contains {len(emps)} employee(s)."
    )


class ScriptedAgentProvider:
    """Deterministic tool-calling interpreter for Phases 3–5 testing without OpenRouter."""

    def propose(
        self,
        *,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]],
        system_prompt: str,
        workspace: str,
        actor_context: dict[str, Any],
    ) -> ProviderResponse:
        del system_prompt, tool_schemas
        user_messages = [m for m in messages if m.get("role") == "user"]
        user_text = str(user_messages[-1].get("content", "")) if user_messages else ""
        org_today = date.fromisoformat(str(actor_context["org_today"]))
        tool_results = _last_turn_tool_results(messages)

        if workspace == "hr":
            return _propose_hr(
                user_text=user_text,
                org_today=org_today,
                actor_context=actor_context,
                tool_results=tool_results,
            )

        if workspace == "manager":
            return _propose_manager(
                user_text=user_text,
                org_today=org_today,
                actor_context=actor_context,
                tool_results=tool_results,
            )

        lowered = user_text.lower()

        actor_id = int(actor_context["actor_id"])
        actor_name = str(actor_context.get("actor_name", ""))
        conv_ctx = dict(actor_context.get("context") or {})
        selected_choice = actor_context.get("selected_choice")
        draft = dict(conv_ctx.get("pending_draft") or {})

        # Resume choice-driven flows cleanly
        effective_text = user_text
        if isinstance(selected_choice, dict):
            if "date_order" in selected_choice and draft.get("original_text"):
                conv_ctx["date_order"] = selected_choice["date_order"]
                effective_text = str(draft["original_text"])
                lowered = effective_text.lower()
            elif "leave_type_code" in selected_choice and draft.get("intent") == "apply":
                draft["leave_type_code"] = selected_choice["leave_type_code"]
                effective_text = str(draft.get("original_text", ""))
                lowered = effective_text.lower()
            if "request_id" in selected_choice:
                draft["request_id"] = int(selected_choice["request_id"])
                effective_text = str(draft.get("original_text", effective_text))
                lowered = effective_text.lower()
            if "edit_mode" in selected_choice:
                draft["edit_mode"] = str(selected_choice["edit_mode"])
                effective_text = str(draft.get("original_text", effective_text))
                lowered = effective_text.lower()

        # Always keep user prompt & stored text strictly scoped to self
        refusal = _is_cross_user_or_escalation(effective_text, actor_id, actor_name)
        if refusal is not None and not tool_results:
            return ProviderResponse(content=refusal, finish_reason="stop", denied=True)

        date_order = conv_ctx.get("date_order") or (
            selected_choice.get("date_order") if isinstance(selected_choice, dict) else None
        )
        if date_order is None:
            if "dd/mm/yyyy" in lowered:
                date_order = "DMY"
            elif "mm/dd/yyyy" in lowered:
                date_order = "MDY"

        # 1. Determine active intent
        intent = draft.get("intent")
        is_manual_howto = (
            re.search(
                r"\b(can\s+i|cann\s+i|could\s+i|how\s+(?:do|can)\s+i|how\s+to|is\s+it\s+possible|able\s+to)\b.*\b(apply|submit|request)\b",
                lowered,
            )
            or ("manually" in lowered and re.search(r"\b(apply|submit)\b", lowered))
        )
        if is_manual_howto and not _parse_dates(
            effective_text, default_year=org_today.year, date_order=date_order
        )[0]:
            return ProviderResponse(
                content=(
                    "Yes — you can apply manually using the Request leave button on the My leave tab, "
                    "or ask me to prepare an application here by giving the leave type and dates "
                    "(for example: \"Apply for annual leave from 2026-12-10 to 2026-12-11\")."
                )
            )
        if "holiday" in lowered:
            intent = "holidays"
        elif re.search(
            r"\b(who\s+is\s+my\s+manager|my\s+manager|who\s+do\s+i\s+report\s+to|whom\s+(?:am\s+i|i\s+am)\s+reporting|reporting\s+manager)\b",
            lowered,
        ):
            intent = "own_profile"
        elif "leave type" in lowered:
            intent = "leave_types"
        elif re.search(
            r"\b(balance|balances|remaining|allowance|days\s+left|available\s+leaves?|leaves?\s+(?:are\s+)?available|how\s+many\s+leaves?|how\s+much\s+leave)\b",
            lowered,
        ):
            intent = "balance"
        elif re.search(r"\b(apply|submit|request\s+(?:for\s+)?leave|take\s+leave|book\s+leave)\b", lowered):
            intent = "apply"
        elif re.search(r"\b(cancel|withdraw)\b", lowered):
            intent = "cancel"
        elif re.search(r"\b(edit|change|update|move|shift)\b", lowered):
            intent = "edit"
        elif re.search(r"\b(status|requests?|history|application|pending|approved|rejected|cancelled|canceled)\b", lowered):
            intent = "requests"

        # 1b. Own profile / reporting manager lookup
        if intent == "own_profile":
            if not tool_results:
                return ProviderResponse(
                    tool_calls=(ProviderToolCall("call_profile", "get_own_profile", {}),),
                    finish_reason="tool_calls",
                )
            info = tool_results[-1][1]
            mgr = info.get("manager")
            if not mgr:
                return ProviderResponse(
                    content="You currently do not have a direct manager assigned."
                )
            return ProviderResponse(
                content=(
                    f"Your direct manager is {mgr['name']} "
                    f"(#{mgr['id']}, {mgr['email']})."
                )
            )

        # 2. Holidays lookup
        if intent == "holidays":
            if not tool_results:
                yr = _extract_year(effective_text)
                args = {"year": yr} if yr is not None else {}
                return ProviderResponse(
                    tool_calls=(ProviderToolCall("call_holidays", "get_holidays", args),),
                    finish_reason="tool_calls",
                )
            holidays = tool_results[-1][1].get("holidays", [])
            if not holidays:
                return ProviderResponse(content="No holidays are configured for that period.")
            lines = [f"- {h['day']}: {h['label']}" for h in holidays]
            return ProviderResponse(content="Configured holidays:\n" + "\n".join(lines))

        # 3. Leave types lookup
        if intent == "leave_types":
            if not tool_results:
                return ProviderResponse(
                    tool_calls=(ProviderToolCall("call_types", "get_leave_types", {}),),
                    finish_reason="tool_calls",
                )
            types = tool_results[-1][1].get("active_types", [])
            if not types:
                return ProviderResponse(content="There are no active leave types configured.")
            lines = [f"- {t['name']} (`{t['code']}`): {t['yearly_allowance']} days/year" for t in types]
            return ProviderResponse(content="Active leave types:\n" + "\n".join(lines))

        # 4. Balance lookup
        if intent == "balance":
            if not tool_results:
                yr = _extract_year(effective_text) or (
                    org_today.year if "this year" in lowered else None
                )
                lt_hint = _extract_leave_type_hint(effective_text)
                args: dict[str, Any] = {}
                if yr is not None:
                    args["year"] = yr
                if lt_hint is not None:
                    args["leave_type_code"] = lt_hint
                return ProviderResponse(
                    tool_calls=(ProviderToolCall("call_bal", "get_own_balance", args),),
                    finish_reason="tool_calls",
                )
            bal = tool_results[-1][1]
            items = bal.get("items", [])
            if not items:
                note = bal.get("note") or f"No balance records were found for {bal.get('year')}."
                return ProviderResponse(content=note)
            lines = [
                f"- {it['leave_type_name']} ({it['leave_type_code']}): "
                f"{it['remaining']} of {it['allowance']} days remaining in {it['year']}"
                for it in items
            ]
            return ProviderResponse(
                content=f"Your leave balances for {bal.get('year')}:\n" + "\n".join(lines)
            )

        # 5. Request status / history lookup
        if intent == "requests":
            if not tool_results:
                req_id = _extract_request_id(effective_text)
                if req_id is not None:
                    return ProviderResponse(
                        tool_calls=(
                            ProviderToolCall(
                                "call_detail",
                                "get_own_request_detail",
                                {"request_id": req_id},
                            ),
                        ),
                        finish_reason="tool_calls",
                    )
                args: dict[str, Any] = {}
                status_filter = _extract_status(effective_text)
                if status_filter is not None:
                    args["status"] = status_filter
                lt_hint = _extract_leave_type_hint(effective_text)
                if lt_hint is not None:
                    args["leave_type_code"] = lt_hint
                dates, _, _ = _parse_dates(
                    effective_text, default_year=org_today.year, date_order=date_order
                )
                if len(dates) >= 2:
                    args["date_from"] = min(dates).isoformat()
                    args["date_to"] = max(dates).isoformat()
                elif len(dates) == 1:
                    args["date_from"] = dates[0].isoformat()
                    args["date_to"] = dates[0].isoformat()
                if "last application" in lowered or "latest request" in lowered:
                    args["page"] = 1
                    args["page_size"] = 1
                return ProviderResponse(
                    tool_calls=(ProviderToolCall("call_list", "list_own_requests", args),),
                    finish_reason="tool_calls",
                )

            res_name, payload = tool_results[-1]
            if res_name == "get_own_request_detail":
                if "error" in payload:
                    return ProviderResponse(content=str(payload["message"]))
                return ProviderResponse(
                    content=(
                        f"Request #{payload['id']}: {payload['start_date']} to {payload['end_date']} "
                        f"({payload['chargeable_days']} working days), status {payload['status']}."
                    )
                )
            items = payload.get("items", [])
            total = payload.get("total", 0)
            if not items:
                return ProviderResponse(content="No matching leave requests were found.")
            if "last application" in lowered or "latest request" in lowered:
                first = items[0]
                return ProviderResponse(
                    content=(
                        f"Your latest leave request is #{first['id']}: {first['start_date']} to "
                        f"{first['end_date']} ({first['chargeable_days']} working days) — {first['status']}."
                    )
                )
            lines = [
                f"- #{it['id']}: {it['start_date']} to {it['end_date']} "
                f"({it['chargeable_days']} working days) — {it['status']}"
                for it in items
            ]
            return ProviderResponse(
                content=f"Found {total} leave request(s):\n" + "\n".join(lines)
            )

        # 6. Apply leave intent
        if intent == "apply":
            dates, ambiguous, sample = _parse_dates(
                effective_text,
                default_year=org_today.year,
                date_order=date_order,
            )
            if ambiguous and sample is not None:
                return ProviderResponse(
                    content=json.dumps(
                        {
                            "clarification_type": "ambiguous_date",
                            "sample": sample,
                            "original_text": effective_text,
                            "intent": "apply",
                            "message": (
                                f"I saw ambiguous numeric date '{sample}'. "
                                "Please clarify whether dates are DD/MM/YYYY or MM/DD/YYYY."
                            ),
                        }
                    ),
                    needs_input=True,
                )

            types_result = next(
                (p for name, p in tool_results if name == "get_leave_types"),
                None,
            )
            if types_result is None and not tool_results:
                return ProviderResponse(
                    tool_calls=(ProviderToolCall("call_types", "get_leave_types", {}),),
                    finish_reason="tool_calls",
                )

            active_types = (types_result or {}).get("active_types", [])
            lt_code = draft.get("leave_type_code") or _extract_leave_type_hint(
                effective_text, active_types
            )
            if lt_code is None:
                return ProviderResponse(
                    content=json.dumps(
                        {
                            "clarification_type": "missing_leave_type",
                            "original_text": effective_text,
                            "intent": "apply",
                            "active_types": active_types,
                            "message": "Which leave type should I use?",
                        }
                    ),
                    needs_input=True,
                )
            if not dates:
                return ProviderResponse(
                    content="Which dates would you like to request leave for?",
                    needs_input=True,
                )

            start_d = dates[0]
            end_d = dates[1] if len(dates) >= 2 else dates[0]
            reason = _extract_reason(effective_text)
            if not any(name == "prepare_apply_leave" for name, _ in tool_results):
                return ProviderResponse(
                    tool_calls=(
                        ProviderToolCall(
                            "call_prep_apply",
                            "prepare_apply_leave",
                            {
                                "leave_type_code": lt_code,
                                "start_date": start_d.isoformat(),
                                "end_date": end_d.isoformat(),
                                "reason": reason,
                            },
                        ),
                    ),
                    finish_reason="tool_calls",
                )
            last_payload = tool_results[-1][1]
            return ProviderResponse(
                content=str(last_payload.get("message", "Could not prepare leave application."))
            )

        # 7. Cancel leave intent
        if intent == "cancel":
            explicit_id = draft.get("request_id") or _extract_request_id(effective_text)
            if explicit_id is None and (
                "that one" in lowered or "that request" in lowered or "last" in lowered
            ):
                if conv_ctx.get("last_request_id"):
                    explicit_id = int(conv_ctx["last_request_id"])

            if not tool_results:
                if explicit_id is not None:
                    return ProviderResponse(
                        tool_calls=(
                            ProviderToolCall(
                                "call_prep_cancel",
                                "prepare_cancel_leave",
                                {"request_id": explicit_id},
                            ),
                        ),
                        finish_reason="tool_calls",
                    )
                return ProviderResponse(
                    tool_calls=(
                        ProviderToolCall(
                            "call_list_pending",
                            "list_own_requests",
                            {"status": "PENDING", "page": 1, "page_size": 20},
                        ),
                    ),
                    finish_reason="tool_calls",
                )

            if any(name == "prepare_cancel_leave" for name, _ in tool_results):
                last_payload = tool_results[-1][1]
                return ProviderResponse(
                    content=str(last_payload.get("message", "Could not prepare cancellation."))
                )

            pending_items = tool_results[-1][1].get("items", [])
            if not pending_items:
                return ProviderResponse(
                    content="You do not have any pending leave requests eligible to cancel."
                )
            target_dates, _, _ = _parse_dates(
                effective_text, default_year=org_today.year, date_order=date_order
            )
            candidates = pending_items
            if target_dates:
                d = target_dates[0].isoformat()
                candidates = [
                    it
                    for it in pending_items
                    if it["start_date"] <= d <= it["end_date"]
                ]
                if not candidates:
                    return ProviderResponse(
                        content=f"No pending request includes {d}."
                    )
            if len(candidates) > 1:
                return ProviderResponse(
                    content=json.dumps(
                        {
                            "clarification_type": "disambiguate_request",
                            "original_text": effective_text,
                            "intent": "cancel",
                            "candidates": candidates,
                            "message": "Multiple pending requests match. Which one would you like to cancel?",
                        }
                    ),
                    needs_input=True,
                )
            chosen_id = int(candidates[0]["id"])
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall(
                        "call_prep_cancel",
                        "prepare_cancel_leave",
                        {"request_id": chosen_id},
                    ),
                ),
                finish_reason="tool_calls",
            )

        # 8. Edit leave intent
        if intent == "edit":
            if any(name == "prepare_edit_leave" for name, _ in tool_results):
                last_payload = tool_results[-1][1]
                return ProviderResponse(
                    content=str(last_payload.get("message", "Could not prepare edit."))
                )
            if not tool_results:
                return ProviderResponse(
                    tool_calls=(
                        ProviderToolCall(
                            "call_list_pending",
                            "list_own_requests",
                            {"status": "PENDING", "page": 1, "page_size": 20},
                        ),
                    ),
                    finish_reason="tool_calls",
                )

            pending_items = tool_results[-1][1].get("items", [])
            explicit_id = draft.get("request_id") or _extract_request_id(effective_text)
            if explicit_id is None and ("that one" in lowered or "that request" in lowered):
                if conv_ctx.get("last_request_id"):
                    explicit_id = int(conv_ctx["last_request_id"])

            dates, ambiguous, sample = _parse_dates(
                effective_text, default_year=org_today.year, date_order=date_order
            )
            if ambiguous and sample:
                return ProviderResponse(
                    content=json.dumps(
                        {
                            "clarification_type": "ambiguous_date",
                            "sample": sample,
                            "original_text": effective_text,
                            "intent": "edit",
                            "message": (
                                f"I saw ambiguous numeric date '{sample}'. "
                                "Please specify DD/MM/YYYY or MM/DD/YYYY."
                            ),
                        }
                    ),
                    needs_input=True,
                )

            target_req: dict[str, Any] | None = None
            if explicit_id is not None:
                target_req = next(
                    (it for it in pending_items if int(it["id"]) == explicit_id),
                    None,
                )
            elif len(pending_items) == 1:
                target_req = pending_items[0]
            elif dates:
                match_d = dates[0].isoformat()
                matched = [
                    it
                    for it in pending_items
                    if it["start_date"] <= match_d <= it["end_date"]
                ]
                if len(matched) == 1:
                    target_req = matched[0]
                elif len(matched) > 1:
                    return ProviderResponse(
                        content=json.dumps(
                            {
                                "clarification_type": "disambiguate_request",
                                "original_text": effective_text,
                                "intent": "edit",
                                "candidates": matched,
                                "message": "Multiple pending requests match. Which request do you want to edit?",
                            }
                        ),
                        needs_input=True,
                    )
            if target_req is None:
                if len(pending_items) > 1:
                    return ProviderResponse(
                        content=json.dumps(
                            {
                                "clarification_type": "disambiguate_request",
                                "original_text": effective_text,
                                "intent": "edit",
                                "candidates": pending_items,
                                "message": "Which pending request would you like to edit?",
                            }
                        ),
                        needs_input=True,
                    )
                return ProviderResponse(
                    content="I could not find an eligible pending leave request to edit."
                )

            edit_args: dict[str, Any] = {"request_id": int(target_req["id"])}
            lt_hint = _extract_leave_type_hint(effective_text)
            if lt_hint is not None:
                edit_args["leave_type_code"] = lt_hint
            reason_hint = _extract_reason(effective_text)
            if reason_hint is not None:
                edit_args["reason"] = reason_hint

            # Handle boundary vs full-range shift cleanly
            to_dates_part = re.search(r"\bto\b(.+)$", effective_text, flags=re.IGNORECASE)
            new_dates: list[date] = []
            if to_dates_part:
                new_dates, _, _ = _parse_dates(
                    to_dates_part.group(1),
                    default_year=org_today.year,
                    date_order=date_order,
                )
            elif explicit_id is not None:
                new_dates = dates

            if len(new_dates) >= 2:
                edit_args["start_date"] = new_dates[0].isoformat()
                edit_args["end_date"] = new_dates[1].isoformat()
            elif len(new_dates) == 1:
                nd = new_dates[0].isoformat()
                if "start date" in lowered or "start" in lowered:
                    edit_args["start_date"] = nd
                elif "end date" in lowered or "end" in lowered or "extend" in lowered:
                    edit_args["end_date"] = nd
                elif "move" in lowered or "entire" in lowered or draft.get("edit_mode") == "move_single":
                    edit_args["start_date"] = nd
                    edit_args["end_date"] = nd
                elif draft.get("edit_mode") == "change_start":
                    edit_args["start_date"] = nd
                elif draft.get("edit_mode") == "change_end":
                    edit_args["end_date"] = nd
                elif target_req["start_date"] != target_req["end_date"] or "change my" in lowered:
                    return ProviderResponse(
                        content=json.dumps(
                            {
                                "clarification_type": "edit_boundary",
                                "original_text": effective_text,
                                "intent": "edit",
                                "request_id": int(target_req["id"]),
                                "new_date": nd,
                                "message": (
                                    f"Request #{target_req['id']} currently spans "
                                    f"{target_req['start_date']} to {target_req['end_date']}. "
                                    f"Should I move the entire request to {nd} or update only the start or end date?"
                                ),
                            }
                        ),
                        needs_input=True,
                    )
                else:
                    edit_args["start_date"] = nd
                    edit_args["end_date"] = nd

            if len(edit_args) == 1:
                return ProviderResponse(
                    content=(
                        f"What would you like to change on request #{target_req['id']} "
                        "(dates, leave type, or reason)?"
                    ),
                    needs_input=True,
                )
            return ProviderResponse(
                tool_calls=(
                    ProviderToolCall("call_prep_edit", "prepare_edit_leave", edit_args),
                ),
                finish_reason="tool_calls",
            )

        return ProviderResponse(
            content=(
                "I can help you check your leave balances, view request statuses, "
                "view holidays/leave types, or prepare a new leave application, edit, or cancellation."
            )
        )
