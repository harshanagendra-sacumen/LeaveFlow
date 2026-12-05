import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  ApiError,
  createEmployee,
  createHoliday,
  createLeaveType,
  deactivateEmployee,
  deleteHoliday,
  getEmployeeBalances,
  getLeaveRequest,
  listLeaveRequests,
  retireLeaveType,
  updateEmployee,
  updateHoliday,
  updateLeaveType,
} from "../../api/client";
import type {
  BalanceItemResponse,
  EmployeeResponse,
  HolidayResponse,
  LeaveRequestListResponse,
  LeaveRequestResponse,
  LeaveStatus,
  LeaveTypeResponse,
  Role,
} from "../../api/types";
import { AlertBanner } from "../../components/AlertBanner";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { ModalDialog } from "../../components/ModalDialog";
import { PaginationControls } from "../../components/PaginationControls";
import { StatusBadge } from "../../components/StatusBadge";
import {
  currentLocalYear,
  formatDate,
  formatDateRange,
  formatWorkingDays,
} from "../../utils/format";
import { BalancesCard } from "../balances/BalancesCard";
import { LeaveRequestDetailModal } from "../leave/LeaveRequestDetailModal";

interface HrEmployeesViewProps {
  token: string;
  employees: EmployeeResponse[];
  onRefreshDirectory: () => Promise<void>;
  onUnauthorized: () => void;
}

export function HrEmployeesView({
  token,
  employees,
  onRefreshDirectory,
  onUnauthorized,
}: HrEmployeesViewProps) {
  const employeeNames = new Map(employees.map((e) => [e.id, e.name]));
  const managerCandidates = employees.filter(
    (e) => e.active && (e.role === "manager" || e.role === "hr"),
  );

  const [notice, setNotice] = useState<{ kind: "success" | "error"; message: string } | null>(
    null,
  );
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<EmployeeResponse | null>(null);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("employee");
  const [managerId, setManagerId] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const [confirmTarget, setConfirmTarget] = useState<EmployeeResponse | null>(null);

  function openCreate() {
    setEditing(null);
    setName("");
    setEmail("");
    setRole("employee");
    setManagerId("");
    setFormError(null);
    setFieldErrors({});
    setModalOpen(true);
  }

  function openEdit(emp: EmployeeResponse) {
    setEditing(emp);
    setName(emp.name);
    setEmail(emp.email);
    setRole(emp.role);
    setManagerId(emp.manager_id !== null ? String(emp.manager_id) : "");
    setFormError(null);
    setFieldErrors({});
    setModalOpen(true);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setFormError(null);
    setFieldErrors({});
    const parsedManagerId = managerId ? Number(managerId) : null;
    try {
      if (editing) {
        const updated = await updateEmployee(token, editing.id, {
          name,
          email,
          role,
          manager_id: parsedManagerId,
        });
        setNotice({ kind: "success", message: `Updated ${updated.name}.` });
      } else {
        const created = await createEmployee(token, {
          name,
          email,
          role,
          manager_id: parsedManagerId,
        });
        setNotice({ kind: "success", message: `Added ${created.name} (#${created.id}).` });
      }
      setModalOpen(false);
      await onRefreshDirectory();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        const nextFields = { ...err.fieldErrors };
        if (err.code === "INVALID_MANAGER" || err.code === "REPORTING_CYCLE") {
          nextFields.manager_id = err.message;
        } else if (err.code === "DUPLICATE_EMAIL") {
          nextFields.email = err.message;
        } else {
          setFormError(err.message);
        }
        setFieldErrors(nextFields);
      } else {
        setFormError(err instanceof Error ? err.message : "Save failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmToggleActive() {
    if (!confirmTarget || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      if (confirmTarget.active) {
        await deactivateEmployee(token, confirmTarget.id);
        setNotice({
          kind: "success",
          message: `Deactivated ${confirmTarget.name}. Historical records remain intact.`,
        });
      } else {
        await updateEmployee(token, confirmTarget.id, { active: true });
        setNotice({ kind: "success", message: `Reactivated ${confirmTarget.name}.` });
      }
      setConfirmTarget(null);
      await onRefreshDirectory();
    } catch (err) {
      setConfirmTarget(null);
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setNotice({
        kind: "error",
        message: err instanceof Error ? err.message : "Operation failed.",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Employees</h1>
          <p className="page-subtitle">
            Manage directory profiles, roles, and reporting managers.
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={openCreate}>
          Add employee
        </button>
      </div>

      {notice && (
        <AlertBanner
          kind={notice.kind}
          message={notice.message}
          onDismiss={() => setNotice(null)}
        />
      )}

      <section className="card">
        <div className="desktop-only-table table-wrap">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Role</th>
                <th>Reporting manager</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {employees.map((emp) => (
                <tr key={emp.id}>
                  <td>
                    <div>
                      <strong>{emp.name}</strong>
                    </div>
                    <div className="helper-text" style={{ margin: 0 }}>
                      {emp.email}
                    </div>
                  </td>
                  <td>
                    <StatusBadge value={emp.role} />
                  </td>
                  <td>
                    {emp.manager_id !== null
                      ? employeeNames.get(emp.manager_id) ?? `Employee #${emp.manager_id}`
                      : "None"}
                  </td>
                  <td>
                    <StatusBadge value={emp.active ? "Active" : "Inactive"} />
                  </td>
                  <td>
                    <div className="actions-cell">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => openEdit(emp)}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className={`btn btn-sm ${emp.active ? "btn-danger" : "btn-secondary"}`}
                        onClick={() => setConfirmTarget(emp)}
                      >
                        {emp.active ? "Deactivate" : "Reactivate"}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="mobile-card-list">
          {employees.map((emp) => (
            <article key={emp.id} className="mobile-request-card">
              <div className="mobile-request-top">
                <span className="mobile-request-dates">{emp.name}</span>
                <StatusBadge value={emp.active ? "Active" : "Inactive"} />
              </div>
              <div className="mobile-request-meta">
                {emp.email} · {emp.role} · Manager:{" "}
                {emp.manager_id !== null
                  ? employeeNames.get(emp.manager_id) ?? `#${emp.manager_id}`
                  : "None"}
              </div>
              <div className="actions-cell">
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => openEdit(emp)}
                >
                  Edit
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${emp.active ? "btn-danger" : "btn-secondary"}`}
                  onClick={() => setConfirmTarget(emp)}
                >
                  {emp.active ? "Deactivate" : "Reactivate"}
                </button>
              </div>
            </article>
          ))}
        </div>
      </section>

      <ModalDialog
        open={modalOpen}
        title={editing ? `Edit ${editing.name}` : "Add employee"}
        onClose={busy ? () => {} : () => setModalOpen(false)}
      >
        {formError && (
          <AlertBanner
            kind="error"
            message={formError}
            onDismiss={() => setFormError(null)}
          />
        )}
        <form onSubmit={handleSubmit} noValidate>
          <div className="field-group">
            <label htmlFor="hr-emp-name">Name</label>
            <input
              id="hr-emp-name"
              type="text"
              className={fieldErrors.name ? "input-invalid" : ""}
              value={name}
              onChange={(e) => setName(e.target.value)}
              disabled={busy}
              required
            />
            {fieldErrors.name && <span className="field-error">{fieldErrors.name}</span>}
          </div>

          <div className="field-group">
            <label htmlFor="hr-emp-email">Email</label>
            <input
              id="hr-emp-email"
              type="email"
              className={fieldErrors.email ? "input-invalid" : ""}
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              disabled={busy}
              required
            />
            {fieldErrors.email && <span className="field-error">{fieldErrors.email}</span>}
          </div>

          <div className="form-grid">
            <div className="field-group">
              <label htmlFor="hr-emp-role">Role</label>
              <select
                id="hr-emp-role"
                value={role}
                onChange={(e) => setRole(e.target.value as Role)}
                disabled={busy}
              >
                <option value="employee">Employee</option>
                <option value="manager">Manager</option>
                <option value="hr">HR</option>
              </select>
            </div>
            <div className="field-group">
              <label htmlFor="hr-emp-manager">Reporting manager</label>
              <select
                id="hr-emp-manager"
                className={fieldErrors.manager_id ? "input-invalid" : ""}
                value={managerId}
                onChange={(e) => setManagerId(e.target.value)}
                disabled={busy}
              >
                <option value="">None</option>
                {managerCandidates.map((m) => (
                  <option key={m.id} value={String(m.id)}>
                    {m.name} ({m.role})
                  </option>
                ))}
              </select>
              {fieldErrors.manager_id && (
                <span className="field-error">{fieldErrors.manager_id}</span>
              )}
            </div>
          </div>

          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy}
              onClick={() => setModalOpen(false)}
            >
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Saving..." : editing ? "Save employee" : "Create employee"}
            </button>
          </div>
        </form>
      </ModalDialog>

      <ConfirmDialog
        open={confirmTarget !== null}
        title={confirmTarget?.active ? "Deactivate employee" : "Reactivate employee"}
        message={
          confirmTarget
            ? confirmTarget.active
              ? `Deactivate ${confirmTarget.name} (${confirmTarget.email})? Historical leave requests and balances remain preserved, and their sign-in token will stop working.`
              : `Reactivate ${confirmTarget.name} (${confirmTarget.email}) so they can sign in and request leave again?`
            : ""
        }
        confirmLabel={confirmTarget?.active ? "Deactivate" : "Reactivate"}
        tone={confirmTarget?.active ? "danger" : "primary"}
        busy={busy}
        onConfirm={() => void handleConfirmToggleActive()}
        onCancel={() => setConfirmTarget(null)}
      />
    </div>
  );
}

interface HrLeaveTypesViewProps {
  token: string;
  leaveTypes: LeaveTypeResponse[];
  onRefreshDirectory: () => Promise<void>;
  onUnauthorized: () => void;
}

export function HrLeaveTypesView({
  token,
  leaveTypes,
  onRefreshDirectory,
  onUnauthorized,
}: HrLeaveTypesViewProps) {
  const [notice, setNotice] = useState<{ kind: "success" | "error"; message: string } | null>(
    null,
  );
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<LeaveTypeResponse | null>(null);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [allowance, setAllowance] = useState<number>(5);
  const [formError, setFormError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [confirmTarget, setConfirmTarget] = useState<LeaveTypeResponse | null>(null);

  function openCreate() {
    setEditing(null);
    setCode("");
    setName("");
    setAllowance(5);
    setFormError(null);
    setFieldErrors({});
    setModalOpen(true);
  }

  function openEdit(lt: LeaveTypeResponse) {
    setEditing(lt);
    setCode(lt.code);
    setName(lt.name);
    setAllowance(lt.yearly_allowance);
    setFormError(null);
    setFieldErrors({});
    setModalOpen(true);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setFormError(null);
    setFieldErrors({});
    try {
      if (editing) {
        const updated = await updateLeaveType(token, editing.id, {
          code,
          name,
          yearly_allowance: Number(allowance),
        });
        setNotice({ kind: "success", message: `Updated ${updated.name}.` });
      } else {
        const created = await createLeaveType(token, {
          code,
          name,
          yearly_allowance: Number(allowance),
        });
        setNotice({ kind: "success", message: `Added leave type ${created.name}.` });
      }
      setModalOpen(false);
      await onRefreshDirectory();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        const nextFields = { ...err.fieldErrors };
        if (err.code === "DUPLICATE_LEAVE_TYPE") {
          nextFields.code = err.message;
        } else {
          setFormError(err.message);
        }
        setFieldErrors(nextFields);
      } else {
        setFormError(err instanceof Error ? err.message : "Save failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmToggle() {
    if (!confirmTarget || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      if (confirmTarget.active) {
        await retireLeaveType(token, confirmTarget.id);
        setNotice({
          kind: "success",
          message: `Retired ${confirmTarget.name}. Existing requests and balances remain preserved.`,
        });
      } else {
        await updateLeaveType(token, confirmTarget.id, { active: true });
        setNotice({ kind: "success", message: `Activated ${confirmTarget.name}.` });
      }
      setConfirmTarget(null);
      await onRefreshDirectory();
    } catch (err) {
      setConfirmTarget(null);
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setNotice({
        kind: "error",
        message: err instanceof Error ? err.message : "Operation failed.",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Leave types</h1>
          <p className="page-subtitle">
            Configure leave categories and default yearly allowances.
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={openCreate}>
          Add leave type
        </button>
      </div>

      <AlertBanner
        kind="info"
        message="Changing a yearly allowance applies to newly initialized annual balances only; existing employee annual balance rows keep their current allowance. Retiring a type blocks new submissions while preserving history."
      />

      {notice && (
        <AlertBanner
          kind={notice.kind}
          message={notice.message}
          onDismiss={() => setNotice(null)}
        />
      )}

      <section className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Leave type</th>
                <th>Code</th>
                <th>Yearly allowance</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {leaveTypes.map((lt) => (
                <tr key={lt.id}>
                  <td>
                    <strong>{lt.name}</strong>
                  </td>
                  <td>
                    <code>{lt.code}</code>
                  </td>
                  <td>
                    {lt.yearly_allowance}{" "}
                    {lt.yearly_allowance === 1 ? "day" : "days"}
                  </td>
                  <td>
                    <StatusBadge value={lt.active ? "Active" : "Retired"} />
                  </td>
                  <td>
                    <div className="actions-cell">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => openEdit(lt)}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className={`btn btn-sm ${lt.active ? "btn-danger" : "btn-secondary"}`}
                        onClick={() => setConfirmTarget(lt)}
                      >
                        {lt.active ? "Retire" : "Activate"}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <ModalDialog
        open={modalOpen}
        title={editing ? `Edit ${editing.name}` : "Add leave type"}
        onClose={busy ? () => {} : () => setModalOpen(false)}
      >
        {formError && (
          <AlertBanner
            kind="error"
            message={formError}
            onDismiss={() => setFormError(null)}
          />
        )}
        <form onSubmit={handleSubmit} noValidate>
          <div className="form-grid">
            <div className="field-group">
              <label htmlFor="hr-type-name">Type name</label>
              <input
                id="hr-type-name"
                type="text"
                className={fieldErrors.name ? "input-invalid" : ""}
                value={name}
                onChange={(e) => setName(e.target.value)}
                disabled={busy}
                required
              />
              {fieldErrors.name && <span className="field-error">{fieldErrors.name}</span>}
            </div>
            <div className="field-group">
              <label htmlFor="hr-type-code">Code</label>
              <input
                id="hr-type-code"
                type="text"
                className={fieldErrors.code ? "input-invalid" : ""}
                value={code}
                onChange={(e) => setCode(e.target.value)}
                disabled={busy}
                required
              />
              {fieldErrors.code && <span className="field-error">{fieldErrors.code}</span>}
            </div>
          </div>

          <div className="field-group">
            <label htmlFor="hr-type-allowance">Yearly allowance (days)</label>
            <input
              id="hr-type-allowance"
              type="number"
              min={0}
              className={fieldErrors.yearly_allowance ? "input-invalid" : ""}
              value={allowance}
              onChange={(e) => setAllowance(Number(e.target.value))}
              disabled={busy}
              required
            />
            {fieldErrors.yearly_allowance && (
              <span className="field-error">{fieldErrors.yearly_allowance}</span>
            )}
            <span className="helper-text">
              Applies to future yearly balance initializations; existing annual rows retain
              their allowance.
            </span>
          </div>

          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy}
              onClick={() => setModalOpen(false)}
            >
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Saving..." : editing ? "Save leave type" : "Create leave type"}
            </button>
          </div>
        </form>
      </ModalDialog>

      <ConfirmDialog
        open={confirmTarget !== null}
        title={confirmTarget?.active ? "Retire leave type" : "Activate leave type"}
        message={
          confirmTarget
            ? confirmTarget.active
              ? `Retire ${confirmTarget.name} (${confirmTarget.code})? Employees will no longer be able to submit new requests for this type, while existing history stays intact.`
              : `Activate ${confirmTarget.name} (${confirmTarget.code}) for new leave submissions?`
            : ""
        }
        confirmLabel={confirmTarget?.active ? "Retire" : "Activate"}
        tone={confirmTarget?.active ? "danger" : "primary"}
        busy={busy}
        onConfirm={() => void handleConfirmToggle()}
        onCancel={() => setConfirmTarget(null)}
      />
    </div>
  );
}

interface HrHolidaysViewProps {
  token: string;
  holidays: HolidayResponse[];
  onRefreshDirectory: () => Promise<void>;
  onUnauthorized: () => void;
}

export function HrHolidaysView({
  token,
  holidays,
  onRefreshDirectory,
  onUnauthorized,
}: HrHolidaysViewProps) {
  const [notice, setNotice] = useState<{ kind: "success" | "error"; message: string } | null>(
    null,
  );
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<HolidayResponse | null>(null);
  const [day, setDay] = useState("");
  const [label, setLabel] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [removeTarget, setRemoveTarget] = useState<HolidayResponse | null>(null);

  function openCreate() {
    setEditing(null);
    setDay("");
    setLabel("");
    setFormError(null);
    setFieldErrors({});
    setModalOpen(true);
  }

  function openEdit(h: HolidayResponse) {
    setEditing(h);
    setDay(h.day);
    setLabel(h.label);
    setFormError(null);
    setFieldErrors({});
    setModalOpen(true);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setFormError(null);
    setFieldErrors({});
    try {
      if (editing) {
        const updated = await updateHoliday(token, editing.day, { label });
        setNotice({
          kind: "success",
          message: `Updated holiday ${formatDate(updated.day)} (${updated.label}).`,
        });
      } else {
        const created = await createHoliday(token, { day, label });
        setNotice({
          kind: "success",
          message: `Added holiday ${formatDate(created.day)} (${created.label}).`,
        });
      }
      setModalOpen(false);
      await onRefreshDirectory();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          onUnauthorized();
          return;
        }
        const nextFields = { ...err.fieldErrors };
        if (err.code === "DUPLICATE_HOLIDAY") {
          nextFields.day = `A holiday already exists on ${formatDate(day)}. Edit that entry in the list or pick a different date.`;
        } else {
          setFormError(err.message);
        }
        setFieldErrors(nextFields);
      } else {
        setFormError(err instanceof Error ? err.message : "Save failed.");
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmRemove() {
    if (!removeTarget || busy) return;
    setBusy(true);
    setNotice(null);
    try {
      await deleteHoliday(token, removeTarget.day);
      setNotice({
        kind: "success",
        message: `Removed holiday ${formatDate(removeTarget.day)} (${removeTarget.label}).`,
      });
      setRemoveTarget(null);
      await onRefreshDirectory();
    } catch (err) {
      setRemoveTarget(null);
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setNotice({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to remove holiday.",
      });
    } finally {
      setBusy(false);
    }
  }

  // Group holidays by calendar year
  const grouped = new Map<string, HolidayResponse[]>();
  for (const h of holidays) {
    const yearKey = h.day.slice(0, 4);
    const bucket = grouped.get(yearKey) ?? [];
    bucket.push(h);
    grouped.set(yearKey, bucket);
  }
  const sortedYears = Array.from(grouped.keys()).sort();

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Holidays</h1>
          <p className="page-subtitle">
            Configured holidays are excluded from new working-day calculations; existing
            requests keep their saved dates.
          </p>
        </div>
        <button type="button" className="btn btn-primary" onClick={openCreate}>
          Add holiday
        </button>
      </div>

      {notice && (
        <AlertBanner
          kind={notice.kind}
          message={notice.message}
          onDismiss={() => setNotice(null)}
        />
      )}

      <section className="card">
        {holidays.length === 0 ? (
          <div className="empty-state">
            <span>No holidays are configured yet.</span>
            <button type="button" className="btn btn-primary" onClick={openCreate}>
              Add holiday
            </button>
          </div>
        ) : (
          sortedYears.map((yr) => (
            <div key={yr} className="holiday-year-group">
              <h2 className="holiday-year-title">{yr}</h2>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Holiday name</th>
                      <th>Date</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(grouped.get(yr) ?? []).map((h) => (
                      <tr key={h.day}>
                        <td>
                          <strong>{h.label}</strong>
                        </td>
                        <td>{formatDate(h.day)}</td>
                        <td>
                          <div className="actions-cell">
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => openEdit(h)}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger btn-sm"
                              onClick={() => setRemoveTarget(h)}
                            >
                              Remove
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))
        )}
      </section>

      <ModalDialog
        open={modalOpen}
        title={editing ? `Edit holiday · ${formatDate(editing.day)}` : "Add holiday"}
        onClose={busy ? () => {} : () => setModalOpen(false)}
      >
        {formError && (
          <AlertBanner
            kind="error"
            message={formError}
            onDismiss={() => setFormError(null)}
          />
        )}
        <form onSubmit={handleSubmit} noValidate>
          <div className="field-group">
            <label htmlFor="hr-holiday-day">Date</label>
            <input
              id="hr-holiday-day"
              type="date"
              className={fieldErrors.day ? "input-invalid" : ""}
              value={day}
              onChange={(e) => setDay(e.target.value)}
              disabled={busy || editing !== null}
              required
            />
            {fieldErrors.day && <span className="field-error">{fieldErrors.day}</span>}
          </div>

          <div className="field-group">
            <label htmlFor="hr-holiday-label">Holiday name</label>
            <input
              id="hr-holiday-label"
              type="text"
              className={fieldErrors.label ? "input-invalid" : ""}
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              disabled={busy}
              required
            />
            {fieldErrors.label && <span className="field-error">{fieldErrors.label}</span>}
          </div>

          <div className="dialog-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy}
              onClick={() => setModalOpen(false)}
            >
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? "Saving..." : editing ? "Save holiday" : "Add holiday"}
            </button>
          </div>
        </form>
      </ModalDialog>

      <ConfirmDialog
        open={removeTarget !== null}
        title="Remove holiday"
        message={
          removeTarget
            ? `Remove ${removeTarget.label} on ${formatDate(removeTarget.day)}? Existing submitted leave requests retain their saved working days.`
            : ""
        }
        confirmLabel="Remove"
        tone="danger"
        busy={busy}
        onConfirm={() => void handleConfirmRemove()}
        onCancel={() => setRemoveTarget(null)}
      />
    </div>
  );
}

interface HrAllRequestsViewProps {
  token: string;
  actor: EmployeeResponse;
  employees: EmployeeResponse[];
  leaveTypes: LeaveTypeResponse[];
  onUnauthorized: () => void;
}

export function HrAllRequestsView({
  token,
  actor,
  employees,
  leaveTypes,
  onUnauthorized,
}: HrAllRequestsViewProps) {
  const employeeNames = new Map(employees.map((e) => [e.id, e.name]));
  const employeesById = new Map(employees.map((e) => [e.id, e]));
  const leaveTypeNames = new Map(leaveTypes.map((lt) => [lt.id, lt.name]));

  const [statusFilter, setStatusFilter] = useState<LeaveStatus | "">("");
  const [employeeFilter, setEmployeeFilter] = useState<number | "">("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const [requestsPage, setRequestsPage] = useState<LeaveRequestListResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: "success" | "error"; message: string } | null>(
    null,
  );

  const [selectedDetail, setSelectedDetail] = useState<LeaveRequestResponse | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoadingId, setDetailLoadingId] = useState<number | null>(null);

  const [balEmployeeId, setBalEmployeeId] = useState<number>(employees[0]?.id ?? actor.id);
  const [balYear, setBalYear] = useState<number>(currentLocalYear());
  const [balances, setBalances] = useState<BalanceItemResponse[]>([]);
  const [balLoading, setBalLoading] = useState(false);
  const [balError, setBalError] = useState<string | null>(null);

  useEffect(() => {
    if (employees.length > 0 && !employees.some((e) => e.id === balEmployeeId)) {
      setBalEmployeeId(employees[0].id);
    }
  }, [employees, balEmployeeId]);

  const loadRequests = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await listLeaveRequests(
          token,
          {
            status: statusFilter,
            employee_id: employeeFilter,
            date_from: dateFrom,
            date_to: dateTo,
            page,
            page_size: pageSize,
          },
          signal,
        );
        setRequestsPage(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(
          err instanceof Error ? err.message : "Failed to load organization requests.",
        );
      } finally {
        setLoading(false);
      }
    },
    [token, statusFilter, employeeFilter, dateFrom, dateTo, page, pageSize, onUnauthorized],
  );

  const loadBalances = useCallback(
    async (signal?: AbortSignal) => {
      setBalLoading(true);
      setBalError(null);
      try {
        const res = await getEmployeeBalances(token, balEmployeeId, balYear, signal);
        setBalances(res.items);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setBalError(err instanceof Error ? err.message : "Failed to load balances.");
      } finally {
        setBalLoading(false);
      }
    },
    [token, balEmployeeId, balYear, onUnauthorized],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadRequests(controller.signal);
    return () => controller.abort();
  }, [loadRequests]);

  useEffect(() => {
    const controller = new AbortController();
    void loadBalances(controller.signal);
    return () => controller.abort();
  }, [loadBalances]);

  async function handleViewDetail(requestId: number) {
    setDetailLoadingId(requestId);
    try {
      const detail = await getLeaveRequest(token, requestId);
      setSelectedDetail(detail);
      setDetailOpen(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setNotice({
        kind: "error",
        message: err instanceof Error ? err.message : "Unable to load detail.",
      });
    } finally {
      setDetailLoadingId(null);
    }
  }

  const hasFilters = Boolean(statusFilter || employeeFilter !== "" || dateFrom || dateTo);
  const selectedOwner = selectedDetail
    ? employeesById.get(selectedDetail.employee_id)
    : undefined;
  const hrIsDirectManager = Boolean(
    selectedOwner && selectedOwner.manager_id === actor.id,
  );

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>All leave requests</h1>
          <p className="page-subtitle">
            Organization-wide visibility. Approval and rejection belong to each employee&apos;s
            current direct manager.
          </p>
        </div>
      </div>

      {notice && (
        <AlertBanner
          kind={notice.kind}
          message={notice.message}
          onDismiss={() => setNotice(null)}
        />
      )}

      <section className="card" aria-labelledby="org-requests-heading">
        <div className="card-header">
          <h2 id="org-requests-heading">Organization requests</h2>
          {requestsPage && (
            <span className="helper-text" style={{ margin: 0 }}>
              {requestsPage.total} matching
            </span>
          )}
        </div>

        <div className="filter-row">
          <div className="field-group">
            <label htmlFor="hr-filter-employee">Employee</label>
            <select
              id="hr-filter-employee"
              value={employeeFilter}
              onChange={(e) => {
                setEmployeeFilter(e.target.value ? Number(e.target.value) : "");
                setPage(1);
              }}
            >
              <option value="">All employees</option>
              {employees.map((emp) => (
                <option key={emp.id} value={emp.id}>
                  {emp.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field-group">
            <label htmlFor="hr-filter-status">Status</label>
            <select
              id="hr-filter-status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as LeaveStatus | "");
                setPage(1);
              }}
            >
              <option value="">All statuses</option>
              <option value="PENDING">Pending</option>
              <option value="APPROVED">Approved</option>
              <option value="REJECTED">Rejected</option>
              <option value="CANCELLED">Cancelled</option>
            </select>
          </div>
          <div className="field-group">
            <label htmlFor="hr-filter-from">From date</label>
            <input
              id="hr-filter-from"
              type="date"
              value={dateFrom}
              onChange={(e) => {
                setDateFrom(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div className="field-group">
            <label htmlFor="hr-filter-to">To date</label>
            <input
              id="hr-filter-to"
              type="date"
              value={dateTo}
              onChange={(e) => {
                setDateTo(e.target.value);
                setPage(1);
              }}
            />
          </div>
          {hasFilters && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setStatusFilter("");
                setEmployeeFilter("");
                setDateFrom("");
                setDateTo("");
                setPage(1);
              }}
            >
              Clear filters
            </button>
          )}
        </div>

        {error && (
          <AlertBanner
            kind="error"
            message={error}
            onDismiss={() => void loadRequests()}
            actionLabel="Retry"
          />
        )}

        {loading && !requestsPage ? (
          <div className="loading-state" role="status">
            Loading organization requests...
          </div>
        ) : !error && (requestsPage?.items.length ?? 0) === 0 ? (
          <div className="empty-state">
            {hasFilters
              ? "No leave requests match the current filters."
              : "No leave requests have been submitted yet."}
          </div>
        ) : (
          requestsPage && (
            <>
              <div className="desktop-only-table table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Employee</th>
                      <th>Dates</th>
                      <th>Leave type</th>
                      <th>Working days</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {requestsPage.items.map((req) => (
                      <tr key={req.id}>
                        <td>
                          <strong>
                            {employeeNames.get(req.employee_id) ?? `Employee #${req.employee_id}`}
                          </strong>
                        </td>
                        <td>{formatDateRange(req.start_date, req.end_date)}</td>
                        <td>
                          {leaveTypeNames.get(req.leave_type_id) ?? `Type #${req.leave_type_id}`}
                        </td>
                        <td>{formatWorkingDays(req.chargeable_days)}</td>
                        <td>
                          <StatusBadge value={req.status} />
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={detailLoadingId === req.id}
                            onClick={() => void handleViewDetail(req.id)}
                          >
                            {detailLoadingId === req.id ? "Loading..." : "Details"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="mobile-card-list">
                {requestsPage.items.map((req) => (
                  <article key={req.id} className="mobile-request-card">
                    <div className="mobile-request-top">
                      <span className="mobile-request-dates">
                        {employeeNames.get(req.employee_id) ?? `Employee #${req.employee_id}`}
                      </span>
                      <StatusBadge value={req.status} />
                    </div>
                    <div className="mobile-request-meta">
                      <strong>{formatDateRange(req.start_date, req.end_date)}</strong> ·{" "}
                      {leaveTypeNames.get(req.leave_type_id) ?? `Type #${req.leave_type_id}`} ·{" "}
                      {formatWorkingDays(req.chargeable_days)}
                    </div>
                    <div className="actions-cell">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={detailLoadingId === req.id}
                        onClick={() => void handleViewDetail(req.id)}
                      >
                        Details
                      </button>
                    </div>
                  </article>
                ))}
              </div>

              <PaginationControls
                page={requestsPage.page}
                pages={requestsPage.pages}
                total={requestsPage.total}
                pageSize={requestsPage.page_size}
                disabled={loading}
                onPageChange={setPage}
                onPageSizeChange={(nextSize) => {
                  setPageSize(nextSize);
                  setPage(1);
                }}
              />
            </>
          )
        )}
      </section>

      <section className="card" aria-labelledby="hr-balance-lookup">
        <div className="card-header">
          <h2 id="hr-balance-lookup">Employee yearly balance</h2>
          <div className="year-controls">
            <label htmlFor="hr-balance-employee">Employee</label>
            <select
              id="hr-balance-employee"
              value={balEmployeeId}
              onChange={(e) => setBalEmployeeId(Number(e.target.value))}
            >
              {employees.map((emp) => (
                <option key={emp.id} value={emp.id}>
                  {emp.name}
                </option>
              ))}
            </select>
          </div>
        </div>
        <BalancesCard
          title={`${employeeNames.get(balEmployeeId) ?? "Employee"} balances`}
          year={balYear}
          items={balances}
          loading={balLoading}
          error={balError}
          onYearChange={setBalYear}
          onRetry={() => void loadBalances()}
        />
      </section>

      <LeaveRequestDetailModal
        open={detailOpen}
        token={token}
        actor={actor}
        request={selectedDetail}
        leaveTypes={leaveTypes}
        employeeNames={employeeNames}
        allowManagerActions={hrIsDirectManager}
        onUnauthorized={onUnauthorized}
        onMutated={async (updated, resultNotice) => {
          setNotice(resultNotice);
          await Promise.all([loadRequests(), loadBalances()]);
          if (updated) {
            setSelectedDetail(updated);
          }
        }}
        onClose={() => setDetailOpen(false)}
      />
    </div>
  );
}
