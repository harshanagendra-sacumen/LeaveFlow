import { FormEvent, useEffect, useState } from "react";
import { ApiError, submitLeaveRequest } from "../../api/client";
import type { LeaveRequestResponse, LeaveTypeResponse } from "../../api/types";
import { AlertBanner } from "../../components/AlertBanner";
import { ModalDialog } from "../../components/ModalDialog";
import { currentLocalIsoDate } from "../../utils/format";

interface RequestLeaveModalProps {
  open: boolean;
  token: string;
  leaveTypes: LeaveTypeResponse[];
  onClose: () => void;
  onSubmitted: (created: LeaveRequestResponse) => Promise<void>;
  onUnauthorized: () => void;
}

export function RequestLeaveModal({
  open,
  token,
  leaveTypes,
  onClose,
  onSubmitted,
  onUnauthorized,
}: RequestLeaveModalProps) {
  const activeTypes = leaveTypes.filter((lt) => lt.active);

  const [leaveTypeId, setLeaveTypeId] = useState<number>(activeTypes[0]?.id ?? 0);
  const [startDate, setStartDate] = useState<string>(currentLocalIsoDate());
  const [endDate, setEndDate] = useState<string>(currentLocalIsoDate());
  const [reason, setReason] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);

  const [formError, setFormError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  useEffect(() => {
    if (activeTypes.length > 0 && !activeTypes.some((t) => t.id === leaveTypeId)) {
      setLeaveTypeId(activeTypes[0].id);
    }
  }, [activeTypes, leaveTypeId]);

  useEffect(() => {
    if (!open) {
      setFormError(null);
      setFieldErrors({});
    }
  }, [open]);

  function mapServerError(err: ApiError): {
    banner: string | null;
    fields: Record<string, string>;
  } {
    const fields: Record<string, string> = { ...err.fieldErrors };
    if (err.code === "INVALID_DATE_RANGE") {
      fields.end_date = err.message;
      return { banner: null, fields };
    }
    if (err.code === "ZERO_CHARGEABLE_DAYS" || err.code === "OVERLAPPING_LEAVE") {
      fields.start_date = err.message;
      return { banner: err.message, fields };
    }
    if (err.code === "RETIRED_LEAVE_TYPE" || err.code === "LEAVE_TYPE_NOT_FOUND") {
      fields.leave_type_id = err.message;
      return { banner: null, fields };
    }
    if (err.code === "INSUFFICIENT_BALANCE") {
      fields.leave_type_id = err.message;
      return { banner: err.message, fields };
    }
    return { banner: err.message, fields };
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;

    const clientErrors: Record<string, string> = {};
    if (!leaveTypeId) {
      clientErrors.leave_type_id = "Select a leave type.";
    }
    if (!startDate) {
      clientErrors.start_date = "Choose a start date.";
    }
    if (!endDate) {
      clientErrors.end_date = "Choose an end date.";
    }
    if (startDate && endDate && endDate < startDate) {
      clientErrors.end_date = "End date must be on or after the start date.";
    }
    if (Object.keys(clientErrors).length > 0) {
      setFieldErrors(clientErrors);
      setFormError(null);
      return;
    }

    setSubmitting(true);
    setFormError(null);
    setFieldErrors({});
    try {
      const created = await submitLeaveRequest(token, {
        leave_type_id: leaveTypeId,
        start_date: startDate,
        end_date: endDate,
        reason: reason.trim() ? reason.trim() : null,
      });
      setReason("");
      await onSubmitted(created);
      onClose();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        const mapped = mapServerError(err);
        setFieldErrors(mapped.fields);
        setFormError(mapped.banner);
      } else {
        setFormError(err instanceof Error ? err.message : "Submission failed.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog
      open={open}
      title="Request leave"
      onClose={submitting ? () => {} : onClose}
    >
      <p className="helper-text" style={{ marginTop: 0, marginBottom: "1rem" }}>
        Weekends and configured company holidays are excluded. The server calculates and
        confirms your working days when you submit.
      </p>

      {formError && (
        <AlertBanner
          kind="error"
          message={formError}
          onDismiss={() => setFormError(null)}
        />
      )}

      {activeTypes.length === 0 ? (
        <div className="empty-state">
          No active leave types are configured. Contact HR to enable a leave type.
        </div>
      ) : (
        <form onSubmit={handleSubmit} noValidate>
          <div className="field-group">
            <label htmlFor="req-leave-type">Leave type</label>
            <select
              id="req-leave-type"
              className={fieldErrors.leave_type_id ? "input-invalid" : ""}
              value={leaveTypeId}
              onChange={(e) => setLeaveTypeId(Number(e.target.value))}
              disabled={submitting}
              aria-invalid={Boolean(fieldErrors.leave_type_id)}
            >
              {activeTypes.map((lt) => (
                <option key={lt.id} value={lt.id}>
                  {lt.name}
                </option>
              ))}
            </select>
            {fieldErrors.leave_type_id && (
              <span className="field-error">{fieldErrors.leave_type_id}</span>
            )}
          </div>

          <div className="form-grid">
            <div className="field-group">
              <label htmlFor="req-start-date">Start date</label>
              <input
                id="req-start-date"
                type="date"
                className={fieldErrors.start_date ? "input-invalid" : ""}
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                disabled={submitting}
                aria-invalid={Boolean(fieldErrors.start_date)}
                required
              />
              {fieldErrors.start_date && (
                <span className="field-error">{fieldErrors.start_date}</span>
              )}
            </div>

            <div className="field-group">
              <label htmlFor="req-end-date">End date</label>
              <input
                id="req-end-date"
                type="date"
                className={fieldErrors.end_date ? "input-invalid" : ""}
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                disabled={submitting}
                aria-invalid={Boolean(fieldErrors.end_date)}
                required
              />
              {fieldErrors.end_date && (
                <span className="field-error">{fieldErrors.end_date}</span>
              )}
            </div>
          </div>

          <div className="field-group">
            <label htmlFor="req-reason">Reason (optional)</label>
            <input
              id="req-reason"
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              disabled={submitting}
              placeholder="Optional note for your manager"
            />
          </div>

          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={submitting}
              onClick={onClose}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={submitting}
            >
              {submitting ? "Submitting..." : "Submit request"}
            </button>
          </div>
        </form>
      )}
    </ModalDialog>
  );
}
