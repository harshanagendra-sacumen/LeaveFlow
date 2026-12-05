import { FormEvent, useEffect, useState } from "react";
import {
  ApiError,
  approveLeaveRequest,
  cancelLeaveRequest,
  editLeaveRequest,
  rejectLeaveRequest,
} from "../../api/client";
import type {
  EmployeeResponse,
  LeaveRequestResponse,
  LeaveTypeResponse,
} from "../../api/types";
import { AlertBanner } from "../../components/AlertBanner";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { ModalDialog } from "../../components/ModalDialog";
import { StatusBadge } from "../../components/StatusBadge";
import {
  currentLocalIsoDate,
  formatDate,
  formatDateRange,
  formatTimestamp,
  formatWorkingDays,
} from "../../utils/format";

interface LeaveRequestDetailModalProps {
  open: boolean;
  token: string;
  actor: EmployeeResponse;
  request: LeaveRequestResponse | null;
  leaveTypes: LeaveTypeResponse[];
  employeeNames: Map<number, string>;
  allowOwnerActions?: boolean;
  allowManagerActions?: boolean;
  onUnauthorized: () => void;
  onMutated: (
    updated: LeaveRequestResponse | null,
    notice: { kind: "success" | "error"; message: string },
  ) => Promise<void>;
  onClose: () => void;
}

export function LeaveRequestDetailModal({
  open,
  token,
  actor,
  request,
  leaveTypes,
  employeeNames,
  allowOwnerActions = false,
  allowManagerActions = false,
  onUnauthorized,
  onMutated,
  onClose,
}: LeaveRequestDetailModalProps) {
  const [editing, setEditing] = useState(false);
  const [editLeaveTypeId, setEditLeaveTypeId] = useState<number>(0);
  const [editStartDate, setEditStartDate] = useState<string>("");
  const [editEndDate, setEditEndDate] = useState<string>("");
  const [editReason, setEditReason] = useState<string>("");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [confirmKind, setConfirmKind] = useState<"cancel" | "approve" | "reject" | null>(
    null,
  );

  useEffect(() => {
    if (request) {
      setEditLeaveTypeId(request.leave_type_id);
      setEditStartDate(request.start_date);
      setEditEndDate(request.end_date);
      setEditReason(request.reason ?? "");
      setEditing(false);
      setLocalError(null);
      setFieldErrors({});
      setConfirmKind(null);
    }
  }, [request, open]);

  if (!request) return null;

  const typeInfo = leaveTypes.find((lt) => lt.id === request.leave_type_id);
  const typeLabel = typeInfo ? typeInfo.name : `Leave type #${request.leave_type_id}`;
  const ownerName = employeeNames.get(request.employee_id) ?? `Employee #${request.employee_id}`;
  const actorName =
    request.acted_by !== null
      ? employeeNames.get(request.acted_by) ?? `Employee #${request.acted_by}`
      : null;

  const isEligiblePendingOwner =
    allowOwnerActions &&
    request.employee_id === actor.id &&
    request.status === "PENDING" &&
    request.start_date > currentLocalIsoDate();

  const canDecide =
    allowManagerActions &&
    request.employee_id !== actor.id &&
    request.status === "PENDING";

  async function handleError(err: unknown) {
    if (err instanceof ApiError) {
      if (err.status === 401) {
        onUnauthorized();
        return;
      }
      const nextFields = { ...err.fieldErrors };
      if (err.code === "INVALID_DATE_RANGE") nextFields.end_date = err.message;
      if (err.code === "ZERO_CHARGEABLE_DAYS" || err.code === "OVERLAPPING_LEAVE") {
        nextFields.start_date = err.message;
      }
      if (err.code === "INSUFFICIENT_BALANCE" || err.code === "RETIRED_LEAVE_TYPE") {
        nextFields.leave_type_id = err.message;
      }
      setFieldErrors(nextFields);
      setLocalError(err.message);
      if (err.status === 409 || err.status === 403 || err.status === 404) {
        await onMutated(null, { kind: "error", message: err.message });
      }
      return;
    }
    setLocalError(err instanceof Error ? err.message : "Operation failed.");
  }

  async function handleEditSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!request || busyAction) return;

    if (editEndDate < editStartDate) {
      setFieldErrors({ end_date: "End date must be on or after the start date." });
      return;
    }

    setBusyAction("edit");
    setLocalError(null);
    setFieldErrors({});
    try {
      const updated = await editLeaveRequest(token, request.id, {
        leave_type_id: editLeaveTypeId,
        start_date: editStartDate,
        end_date: editEndDate,
        reason: editReason.trim() ? editReason.trim() : null,
      });
      setEditing(false);
      await onMutated(updated, {
        kind: "success",
        message: `Updated ${typeLabel} (${formatDateRange(updated.start_date, updated.end_date)}, ${formatWorkingDays(updated.chargeable_days)}).`,
      });
    } catch (err) {
      await handleError(err);
    } finally {
      setBusyAction(null);
    }
  }

  async function handleConfirmedAction(action: "cancel" | "approve" | "reject") {
    if (!request || busyAction) return;
    setBusyAction(action);
    setLocalError(null);
    try {
      const updated =
        action === "approve"
          ? await approveLeaveRequest(token, request.id)
          : action === "reject"
            ? await rejectLeaveRequest(token, request.id)
            : await cancelLeaveRequest(token, request.id);
      setConfirmKind(null);
      const verb =
        action === "approve"
          ? "Approved"
          : action === "reject"
            ? "Rejected"
            : "Cancelled";
      await onMutated(updated, {
        kind: "success",
        message: `${verb} ${typeLabel} for ${formatDateRange(updated.start_date, updated.end_date)} (${formatWorkingDays(updated.chargeable_days)}).`,
      });
      if (action === "approve" || action === "reject") {
        onClose();
      }
    } catch (err) {
      setConfirmKind(null);
      await handleError(err);
    } finally {
      setBusyAction(null);
    }
  }

  const rangeLabel = formatDateRange(request.start_date, request.end_date);
  const daysLabel = formatWorkingDays(request.chargeable_days);

  return (
    <>
      <ModalDialog
        open={open}
        title={`Leave request · ${rangeLabel}`}
        onClose={busyAction ? () => {} : onClose}
        maxWidth="620px"
      >
        {localError && (
          <AlertBanner
            kind="error"
            message={localError}
            onDismiss={() => setLocalError(null)}
          />
        )}

        <dl className="detail-dl">
          <div>
            <dt>Employee</dt>
            <dd>{ownerName}</dd>
          </div>
          <div>
            <dt>Status</dt>
            <dd>
              <StatusBadge value={request.status} />
            </dd>
          </div>
          <div>
            <dt>Leave type</dt>
            <dd>{typeLabel}</dd>
          </div>
          <div>
            <dt>Dates</dt>
            <dd>{rangeLabel}</dd>
          </div>
          <div>
            <dt>Duration</dt>
            <dd>
              <strong>{daysLabel}</strong>
            </dd>
          </div>
          <div>
            <dt>Submitted</dt>
            <dd>{formatTimestamp(request.created_at)}</dd>
          </div>
          <div>
            <dt>Reason</dt>
            <dd>{request.reason ?? "No reason provided"}</dd>
          </div>
          <div>
            <dt>Decision</dt>
            <dd>
              {actorName && request.acted_at
                ? `${actorName} · ${formatTimestamp(request.acted_at)}`
                : "Awaiting direct manager"}
            </dd>
          </div>
        </dl>

        <div className="field-group">
          <span className="inline-label">
            Confirmed working dates (weekends &amp; holidays excluded)
          </span>
          <div className="pill-list">
            {request.work_dates.map((day) => (
              <span className="date-pill" key={day}>
                {formatDate(day)}
              </span>
            ))}
          </div>
        </div>

        {isEligiblePendingOwner && editing && (
          <form onSubmit={handleEditSubmit} noValidate style={{ marginTop: "1rem" }}>
            <h3 style={{ marginTop: 0, marginBottom: "0.75rem" }}>Edit request</h3>
            <div className="form-grid">
              <div className="field-group">
                <label htmlFor="detail-edit-type">Leave type</label>
                <select
                  id="detail-edit-type"
                  className={fieldErrors.leave_type_id ? "input-invalid" : ""}
                  value={editLeaveTypeId}
                  onChange={(e) => setEditLeaveTypeId(Number(e.target.value))}
                  disabled={busyAction !== null}
                >
                  {leaveTypes
                    .filter((lt) => lt.active || lt.id === request.leave_type_id)
                    .map((lt) => (
                      <option key={lt.id} value={lt.id}>
                        {lt.name}
                      </option>
                    ))}
                </select>
                {fieldErrors.leave_type_id && (
                  <span className="field-error">{fieldErrors.leave_type_id}</span>
                )}
              </div>
              <div className="field-group">
                <label htmlFor="detail-edit-start">Start date</label>
                <input
                  id="detail-edit-start"
                  type="date"
                  className={fieldErrors.start_date ? "input-invalid" : ""}
                  value={editStartDate}
                  onChange={(e) => setEditStartDate(e.target.value)}
                  disabled={busyAction !== null}
                  required
                />
                {fieldErrors.start_date && (
                  <span className="field-error">{fieldErrors.start_date}</span>
                )}
              </div>
              <div className="field-group">
                <label htmlFor="detail-edit-end">End date</label>
                <input
                  id="detail-edit-end"
                  type="date"
                  className={fieldErrors.end_date ? "input-invalid" : ""}
                  value={editEndDate}
                  onChange={(e) => setEditEndDate(e.target.value)}
                  disabled={busyAction !== null}
                  required
                />
                {fieldErrors.end_date && (
                  <span className="field-error">{fieldErrors.end_date}</span>
                )}
              </div>
            </div>
            <div className="field-group">
              <label htmlFor="detail-edit-reason">Reason</label>
              <input
                id="detail-edit-reason"
                type="text"
                value={editReason}
                onChange={(e) => setEditReason(e.target.value)}
                disabled={busyAction !== null}
                placeholder="Optional reason"
              />
            </div>
            <div className="dialog-actions">
              <button
                type="button"
                className="btn btn-secondary"
                disabled={busyAction !== null}
                onClick={() => setEditing(false)}
              >
                Discard edits
              </button>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={busyAction !== null}
              >
                {busyAction === "edit" ? "Saving..." : "Save changes"}
              </button>
            </div>
          </form>
        )}

        <div className="dialog-actions" style={{ marginTop: "1rem" }}>
          {isEligiblePendingOwner && !editing && (
            <>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={busyAction !== null}
                onClick={() => setEditing(true)}
              >
                Edit request
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={busyAction !== null}
                onClick={() => setConfirmKind("cancel")}
              >
                Cancel request
              </button>
            </>
          )}
          {canDecide && (
            <>
              <button
                type="button"
                className="btn btn-danger"
                disabled={busyAction !== null}
                onClick={() => setConfirmKind("reject")}
              >
                Reject
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={busyAction !== null}
                onClick={() => setConfirmKind("approve")}
              >
                Approve
              </button>
            </>
          )}
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busyAction !== null}
            onClick={onClose}
          >
            Close
          </button>
        </div>
      </ModalDialog>

      <ConfirmDialog
        open={confirmKind === "cancel"}
        title="Cancel leave request"
        message={`Cancel your ${typeLabel} request for ${rangeLabel} (${daysLabel})?`}
        confirmLabel="Confirm cancellation"
        tone="danger"
        busy={busyAction === "cancel"}
        onConfirm={() => void handleConfirmedAction("cancel")}
        onCancel={() => setConfirmKind(null)}
      />

      <ConfirmDialog
        open={confirmKind === "approve"}
        title="Approve leave request"
        message={`Approve ${ownerName}'s ${daysLabel}, ${rangeLabel}?`}
        confirmLabel="Approve"
        tone="primary"
        busy={busyAction === "approve"}
        onConfirm={() => void handleConfirmedAction("approve")}
        onCancel={() => setConfirmKind(null)}
      />

      <ConfirmDialog
        open={confirmKind === "reject"}
        title="Reject leave request"
        message={`Reject ${ownerName}'s ${daysLabel}, ${rangeLabel}?`}
        confirmLabel="Reject"
        tone="danger"
        busy={busyAction === "reject"}
        onConfirm={() => void handleConfirmedAction("reject")}
        onCancel={() => setConfirmKind(null)}
      />
    </>
  );
}
