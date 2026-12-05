import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  cancelLeaveRequest,
  getEmployeeBalances,
  getLeaveRequest,
  getMyManager,
  listLeaveRequests,
} from "../../api/client";
import type {
  BalanceItemResponse,
  EmployeeResponse,
  HolidayResponse,
  LeaveRequestFilters,
  LeaveRequestListResponse,
  LeaveRequestResponse,
  LeaveStatus,
  LeaveTypeResponse,
} from "../../api/types";
import { AlertBanner } from "../../components/AlertBanner";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { PaginationControls } from "../../components/PaginationControls";
import { StatusBadge } from "../../components/StatusBadge";
import {
  currentLocalIsoDate,
  currentLocalYear,
  formatDate,
  formatDateRange,
  formatWorkingDays,
} from "../../utils/format";
import { BalancesCard } from "../balances/BalancesCard";
import { LeaveRequestDetailModal } from "./LeaveRequestDetailModal";
import { RequestLeaveModal } from "./RequestLeaveModal";

interface EmployeeLeaveWorkspaceProps {
  token: string;
  actor: EmployeeResponse;
  leaveTypes: LeaveTypeResponse[];
  holidays: HolidayResponse[];
  employeeNames: Map<number, string>;
  onUnauthorized: () => void;
}

export function EmployeeLeaveWorkspace({
  token,
  actor,
  leaveTypes,
  holidays,
  employeeNames,
  onUnauthorized,
}: EmployeeLeaveWorkspaceProps) {
  const [year, setYear] = useState<number>(currentLocalYear());
  const [balances, setBalances] = useState<BalanceItemResponse[]>([]);
  const [balancesLoading, setBalancesLoading] = useState(false);
  const [balancesError, setBalancesError] = useState<string | null>(null);

  const [requestModalOpen, setRequestModalOpen] = useState(false);
  const [notice, setNotice] = useState<{
    kind: "success" | "error" | "info";
    message: string;
  } | null>(null);

  const [filters, setFilters] = useState<LeaveRequestFilters>({
    status: "",
    date_from: "",
    date_to: "",
    page: 1,
    page_size: 10,
  });
  const [requestsPage, setRequestsPage] = useState<LeaveRequestListResponse | null>(null);
  const [requestsLoading, setRequestsLoading] = useState(false);
  const [requestsError, setRequestsError] = useState<string | null>(null);

  const [selectedDetail, setSelectedDetail] = useState<LeaveRequestResponse | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoadingId, setDetailLoadingId] = useState<number | null>(null);

  const [cancelTarget, setCancelTarget] = useState<LeaveRequestResponse | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const [reportingManager, setReportingManager] = useState<EmployeeResponse | null>(null);
  const [managerLoading, setManagerLoading] = useState(false);

  useEffect(() => {
    if (actor.manager_id === null) {
      setReportingManager(null);
      return;
    }
    const controller = new AbortController();
    setManagerLoading(true);
    void getMyManager(token, controller.signal)
      .then((mgr) => setReportingManager(mgr))
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
        }
      })
      .finally(() => setManagerLoading(false));
    return () => controller.abort();
  }, [token, actor.manager_id, onUnauthorized]);

  const loadBalances = useCallback(
    async (signal?: AbortSignal, targetYear: number = year) => {
      setBalancesLoading(true);
      setBalancesError(null);
      try {
        const res = await getEmployeeBalances(token, actor.id, targetYear, signal);
        setBalances(res.items);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setBalancesError(err instanceof Error ? err.message : "Failed to load balances.");
      } finally {
        setBalancesLoading(false);
      }
    },
    [token, actor.id, year, onUnauthorized],
  );

  const loadRequests = useCallback(
    async (signal?: AbortSignal) => {
      setRequestsLoading(true);
      setRequestsError(null);
      try {
        const res = await listLeaveRequests(
          token,
          { ...filters, employee_id: actor.id },
          signal,
        );
        setRequestsPage(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError) {
          if (err.status === 401) {
            onUnauthorized();
            return;
          }
          setRequestsError(err.message);
        } else {
          setRequestsError(
            err instanceof Error ? err.message : "Failed to load leave requests.",
          );
        }
      } finally {
        setRequestsLoading(false);
      }
    },
    [token, actor.id, filters, onUnauthorized],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadBalances(controller.signal);
    return () => controller.abort();
  }, [loadBalances]);

  useEffect(() => {
    const controller = new AbortController();
    void loadRequests(controller.signal);
    return () => controller.abort();
  }, [loadRequests]);

  useEffect(() => {
    const onFocus = () => {
      void loadBalances();
      void loadRequests();
    };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [loadBalances, loadRequests]);

  async function refreshAll(selectedId?: number, targetYear?: number) {
    await Promise.all([loadBalances(undefined, targetYear), loadRequests()]);
    if (selectedId !== undefined && detailOpen) {
      try {
        const fresh = await getLeaveRequest(token, selectedId);
        setSelectedDetail(fresh);
      } catch {
        setDetailOpen(false);
        setSelectedDetail(null);
      }
    }
  }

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
        message: err instanceof Error ? err.message : "Unable to load request detail.",
      });
    } finally {
      setDetailLoadingId(null);
    }
  }

  async function handleConfirmCancel() {
    if (!cancelTarget || cancelling) return;
    setCancelling(true);
    setNotice(null);
    const typeName = leaveTypeNames.get(cancelTarget.leave_type_id) ?? "Leave";
    try {
      const updated = await cancelLeaveRequest(token, cancelTarget.id);
      setCancelTarget(null);
      setNotice({
        kind: "success",
        message: `Cancelled ${typeName} for ${formatDateRange(updated.start_date, updated.end_date)} (${formatWorkingDays(updated.chargeable_days)}).`,
      });
      await refreshAll(selectedDetail?.id === updated.id ? updated.id : undefined);
    } catch (err) {
      setCancelTarget(null);
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setNotice({
        kind: "error",
        message: err instanceof ApiError ? err.message : "Cancellation failed.",
      });
      await refreshAll(selectedDetail?.id);
    } finally {
      setCancelling(false);
    }
  }

  const leaveTypeNames = new Map(leaveTypes.map((lt) => [lt.id, lt.name]));
  const reportingManagerName =
    reportingManager?.name ??
    (actor.manager_id !== null ? employeeNames.get(actor.manager_id) ?? null : null);
  const hasActiveFilters = Boolean(
    filters.status || filters.date_from || filters.date_to,
  );
  const todayIso = currentLocalIsoDate();

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>My leave</h1>
          <p className="page-subtitle">
            Check your balances, submit leave, and track manager decisions.
          </p>
        </div>
        <div className="page-header-actions">
          <div className="manager-pill" aria-label="Reporting manager">
            <span className="manager-pill-label">Reporting manager:</span>{" "}
            <strong>
              {reportingManagerName ??
                (actor.manager_id === null
                  ? "None assigned"
                  : managerLoading
                    ? "Loading..."
                    : `#${actor.manager_id}`)}
            </strong>
          </div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => setRequestModalOpen(true)}
          >
            Request leave
          </button>
        </div>
      </div>

      {notice && (
        <AlertBanner
          kind={notice.kind}
          message={notice.message}
          onDismiss={() => setNotice(null)}
        />
      )}

      <BalancesCard
        title="My balances"
        year={year}
        items={balances}
        loading={balancesLoading}
        error={balancesError}
        onYearChange={setYear}
        onRetry={() => void loadBalances()}
      />

      <section className="card" aria-labelledby="my-requests-heading">
        <div className="card-header">
          <h2 id="my-requests-heading">My requests</h2>
          {requestsPage && (
            <span className="helper-text" style={{ margin: 0 }}>
              {requestsPage.total} total
            </span>
          )}
        </div>

        <div className="filter-row">
          <div className="field-group">
            <label htmlFor="emp-filter-status">Status</label>
            <select
              id="emp-filter-status"
              value={filters.status ?? ""}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  status: e.target.value as LeaveStatus | "",
                  page: 1,
                }))
              }
            >
              <option value="">All statuses</option>
              <option value="PENDING">Pending</option>
              <option value="APPROVED">Approved</option>
              <option value="REJECTED">Rejected</option>
              <option value="CANCELLED">Cancelled</option>
            </select>
          </div>
          <div className="field-group">
            <label htmlFor="emp-filter-from">From date</label>
            <input
              id="emp-filter-from"
              type="date"
              value={filters.date_from ?? ""}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  date_from: e.target.value,
                  page: 1,
                }))
              }
            />
          </div>
          <div className="field-group">
            <label htmlFor="emp-filter-to">To date</label>
            <input
              id="emp-filter-to"
              type="date"
              value={filters.date_to ?? ""}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  date_to: e.target.value,
                  page: 1,
                }))
              }
            />
          </div>
          {hasActiveFilters && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() =>
                setFilters((prev) => ({
                  ...prev,
                  status: "",
                  date_from: "",
                  date_to: "",
                  page: 1,
                }))
              }
            >
              Clear filters
            </button>
          )}
        </div>

        {requestsError && (
          <AlertBanner
            kind="error"
            message={requestsError}
            onDismiss={() => void loadRequests()}
            actionLabel="Retry"
          />
        )}

        {requestsLoading && !requestsPage ? (
          <div className="loading-state" role="status">
            Loading your requests...
          </div>
        ) : !requestsError && (requestsPage?.items.length ?? 0) === 0 ? (
          hasActiveFilters ? (
            <div className="empty-state">
              <span>No leave requests match the current filters.</span>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() =>
                  setFilters((prev) => ({
                    ...prev,
                    status: "",
                    date_from: "",
                    date_to: "",
                    page: 1,
                  }))
                }
              >
                Clear filters
              </button>
            </div>
          ) : (
            <div className="empty-state">
              <span>You have not submitted any leave requests yet.</span>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setRequestModalOpen(true)}
              >
                Request leave
              </button>
            </div>
          )
        ) : (
          requestsPage && (
            <>
              <div className="desktop-only-table table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Dates</th>
                      <th>Leave type</th>
                      <th>Working days</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {requestsPage.items.map((req) => {
                      const canCancel =
                        req.status === "PENDING" && req.start_date > todayIso;
                      return (
                        <tr key={req.id}>
                          <td>
                            <strong>{formatDateRange(req.start_date, req.end_date)}</strong>
                          </td>
                          <td>
                            {leaveTypeNames.get(req.leave_type_id) ??
                              `Type #${req.leave_type_id}`}
                          </td>
                          <td>{formatWorkingDays(req.chargeable_days)}</td>
                          <td>
                            <StatusBadge value={req.status} />
                          </td>
                          <td>
                            <div className="actions-cell">
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                disabled={detailLoadingId === req.id}
                                onClick={() => void handleViewDetail(req.id)}
                              >
                                {detailLoadingId === req.id ? "Loading..." : "Details"}
                              </button>
                              {canCancel && (
                                <button
                                  type="button"
                                  className="btn btn-danger btn-sm"
                                  disabled={cancelling}
                                  onClick={() => setCancelTarget(req)}
                                >
                                  Cancel
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className="mobile-card-list">
                {requestsPage.items.map((req) => {
                  const canCancel =
                    req.status === "PENDING" && req.start_date > todayIso;
                  return (
                    <article key={req.id} className="mobile-request-card">
                      <div className="mobile-request-top">
                        <span className="mobile-request-dates">
                          {formatDateRange(req.start_date, req.end_date)}
                        </span>
                        <StatusBadge value={req.status} />
                      </div>
                      <div className="mobile-request-meta">
                        {leaveTypeNames.get(req.leave_type_id) ??
                          `Type #${req.leave_type_id}`}{" "}
                        · {formatWorkingDays(req.chargeable_days)}
                      </div>
                      <div className="actions-cell">
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          disabled={detailLoadingId === req.id}
                          onClick={() => void handleViewDetail(req.id)}
                        >
                          {detailLoadingId === req.id ? "Loading..." : "Details"}
                        </button>
                        {canCancel && (
                          <button
                            type="button"
                            className="btn btn-danger btn-sm"
                            disabled={cancelling}
                            onClick={() => setCancelTarget(req)}
                          >
                            Cancel
                          </button>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>

              <PaginationControls
                page={requestsPage.page}
                pages={requestsPage.pages}
                total={requestsPage.total}
                pageSize={requestsPage.page_size}
                disabled={requestsLoading}
                onPageChange={(nextPage) =>
                  setFilters((prev) => ({ ...prev, page: nextPage }))
                }
                onPageSizeChange={(nextSize) =>
                  setFilters((prev) => ({ ...prev, page_size: nextSize, page: 1 }))
                }
              />
            </>
          )
        )}
      </section>

      <section className="card" aria-labelledby="holidays-ref-heading">
        <div className="card-header">
          <h2 id="holidays-ref-heading">Company holidays</h2>
        </div>
        {holidays.length === 0 ? (
          <div className="empty-state">No company holidays configured.</div>
        ) : (
          <div className="pill-list">
            {holidays.map((h) => (
              <span className="date-pill" key={h.day}>
                {formatDate(h.day)} · {h.label}
              </span>
            ))}
          </div>
        )}
      </section>

      <RequestLeaveModal
        open={requestModalOpen}
        token={token}
        leaveTypes={leaveTypes}
        onClose={() => setRequestModalOpen(false)}
        onUnauthorized={onUnauthorized}
        onSubmitted={async (created) => {
          const typeName = leaveTypeNames.get(created.leave_type_id) ?? "Leave";
          const reqYear = Number(
            (created.work_dates[0] ?? created.start_date).slice(0, 4),
          );
          if (!Number.isNaN(reqYear) && reqYear !== year) {
            setYear(reqYear);
          }
          setNotice({
            kind: "success",
            message: `Submitted ${typeName} for ${formatDateRange(created.start_date, created.end_date)} — ${formatWorkingDays(created.chargeable_days)} (Pending). Your balance updates only when your direct manager approves.`,
          });
          setSelectedDetail(created);
          await refreshAll(undefined, Number.isNaN(reqYear) ? year : reqYear);
        }}
      />

      <LeaveRequestDetailModal
        open={detailOpen}
        token={token}
        actor={actor}
        request={selectedDetail}
        leaveTypes={leaveTypes}
        employeeNames={employeeNames}
        allowOwnerActions
        onUnauthorized={onUnauthorized}
        onMutated={async (updated, resultNotice) => {
          setNotice(resultNotice);
          await refreshAll(updated?.id ?? selectedDetail?.id);
        }}
        onClose={() => setDetailOpen(false)}
      />

      <ConfirmDialog
        open={cancelTarget !== null}
        title="Cancel leave request"
        message={
          cancelTarget
            ? `Cancel your ${leaveTypeNames.get(cancelTarget.leave_type_id) ?? "leave"} request for ${formatDateRange(cancelTarget.start_date, cancelTarget.end_date)} (${formatWorkingDays(cancelTarget.chargeable_days)})?`
            : ""
        }
        confirmLabel="Confirm cancellation"
        tone="danger"
        busy={cancelling}
        onConfirm={() => void handleConfirmCancel()}
        onCancel={() => setCancelTarget(null)}
      />
    </div>
  );
}
