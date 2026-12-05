import { Fragment, useCallback, useEffect, useState } from "react";
import {
  ApiError,
  approveLeaveRequest,
  getEmployeeBalances,
  getLeaveRequest,
  listLeaveRequests,
  rejectLeaveRequest,
} from "../../api/client";
import type {
  BalanceItemResponse,
  EmployeeResponse,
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
  currentLocalYear,
  formatDate,
  formatDateRange,
  formatTimestamp,
  formatWorkingDays,
} from "../../utils/format";
import { BalancesCard } from "../balances/BalancesCard";
import { LeaveRequestDetailModal } from "../leave/LeaveRequestDetailModal";

interface ManagerQueueWorkspaceProps {
  token: string;
  actor: EmployeeResponse;
  employees: EmployeeResponse[];
  leaveTypes: LeaveTypeResponse[];
  onUnauthorized: () => void;
}

type QueueViewMode = "pending" | "decided";

export function ManagerQueueWorkspace({
  token,
  actor,
  employees,
  leaveTypes,
  onUnauthorized,
}: ManagerQueueWorkspaceProps) {
  const directReports = employees.filter((e) => e.manager_id === actor.id);
  const employeeNames = new Map(employees.map((e) => [e.id, e.name]));
  const leaveTypeNames = new Map(leaveTypes.map((lt) => [lt.id, lt.name]));

  const [viewMode, setViewMode] = useState<QueueViewMode>("pending");
  const [decidedStatus, setDecidedStatus] = useState<LeaveStatus | "">("");
  const [employeeFilter, setEmployeeFilter] = useState<number | "">("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  const [queuePage, setQueuePage] = useState<LeaveRequestListResponse | null>(null);
  const [queueLoading, setQueueLoading] = useState(false);
  const [queueError, setQueueError] = useState<string | null>(null);

  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<LeaveRequestResponse | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoadingId, setDetailLoadingId] = useState<number | null>(null);

  const [confirmDecision, setConfirmDecision] = useState<{
    request: LeaveRequestResponse;
    action: "approve" | "reject";
  } | null>(null);
  const [busyDecision, setBusyDecision] = useState(false);
  const [notice, setNotice] = useState<{
    kind: "success" | "error";
    message: string;
  } | null>(null);

  const [balanceEmployeeId, setBalanceEmployeeId] = useState<number>(
    directReports[0]?.id ?? actor.id,
  );
  const [balanceYear, setBalanceYear] = useState<number>(currentLocalYear());
  const [balances, setBalances] = useState<BalanceItemResponse[]>([]);
  const [balancesLoading, setBalancesLoading] = useState(false);
  const [balancesError, setBalancesError] = useState<string | null>(null);

  useEffect(() => {
    if (!directReports.some((e) => e.id === balanceEmployeeId)) {
      setBalanceEmployeeId(directReports[0]?.id ?? actor.id);
    }
  }, [directReports, actor.id, balanceEmployeeId]);

  const activeFilters: LeaveRequestFilters = {
    status: viewMode === "pending" ? "PENDING" : decidedStatus,
    employee_id: employeeFilter,
    date_from: dateFrom,
    date_to: dateTo,
    page,
    page_size: pageSize,
  };

  const loadQueue = useCallback(
    async (signal?: AbortSignal) => {
      setQueueLoading(true);
      setQueueError(null);
      try {
        const res = await listLeaveRequests(token, activeFilters, signal);
        setQueuePage(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setQueueError(err instanceof Error ? err.message : "Failed to load team queue.");
      } finally {
        setQueueLoading(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [token, viewMode, decidedStatus, employeeFilter, dateFrom, dateTo, page, pageSize, onUnauthorized],
  );

  const loadSelectedBalances = useCallback(
    async (
      signal?: AbortSignal,
      targetEmployeeId: number = balanceEmployeeId,
      targetYear: number = balanceYear,
    ) => {
      setBalancesLoading(true);
      setBalancesError(null);
      try {
        const res = await getEmployeeBalances(
          token,
          targetEmployeeId,
          targetYear,
          signal,
        );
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
    [token, balanceEmployeeId, balanceYear, onUnauthorized],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadQueue(controller.signal);
    return () => controller.abort();
  }, [loadQueue]);

  useEffect(() => {
    const controller = new AbortController();
    void loadSelectedBalances(controller.signal);
    return () => controller.abort();
  }, [loadSelectedBalances]);

  useEffect(() => {
    const onFocus = () => {
      void loadQueue();
      void loadSelectedBalances();
    };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [loadQueue, loadSelectedBalances]);

  async function refreshAfterAction(
    requestId?: number,
    targetEmployeeId?: number,
    targetYear?: number,
  ) {
    await Promise.all([
      loadQueue(),
      loadSelectedBalances(undefined, targetEmployeeId, targetYear),
    ]);
    if (requestId !== undefined && detailOpen) {
      try {
        const fresh = await getLeaveRequest(token, requestId);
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

  async function executeDecision() {
    if (!confirmDecision || busyDecision) return;
    const { request, action } = confirmDecision;
    setBusyDecision(true);
    setNotice(null);
    const empName = employeeNames.get(request.employee_id) ?? `Employee #${request.employee_id}`;
    try {
      const updated =
        action === "approve"
          ? await approveLeaveRequest(token, request.id)
          : await rejectLeaveRequest(token, request.id);
      setConfirmDecision(null);
      setNotice({
        kind: "success",
        message: `${action === "approve" ? "Approved" : "Rejected"} ${empName}'s ${formatWorkingDays(updated.chargeable_days)} (${formatDateRange(updated.start_date, updated.end_date)}).`,
      });
      const reqYear = Number((updated.work_dates[0] ?? updated.start_date).slice(0, 4));
      setBalanceEmployeeId(updated.employee_id);
      if (!Number.isNaN(reqYear)) {
        setBalanceYear(reqYear);
      }
      await refreshAfterAction(
        selectedDetail?.id === request.id ? request.id : undefined,
        updated.employee_id,
        Number.isNaN(reqYear) ? balanceYear : reqYear,
      );
    } catch (err) {
      setConfirmDecision(null);
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setNotice({
        kind: "error",
        message: err instanceof ApiError ? err.message : "Decision failed.",
      });
      await refreshAfterAction(
        selectedDetail?.id === request.id ? request.id : undefined,
        request.employee_id,
      );
    } finally {
      setBusyDecision(false);
    }
  }

  // Keep the manager's own leave requests outside the approval queue (manage those in "My leave").
  const rawItems = queuePage?.items ?? [];
  const queueItems = rawItems.filter((req) => {
    if (req.employee_id === actor.id) return false;
    if (viewMode === "decided" && decidedStatus === "" && req.status === "PENDING") {
      return false;
    }
    return true;
  });

  const hasFilters = Boolean(
    employeeFilter !== "" || dateFrom || dateTo || (viewMode === "decided" && decidedStatus),
  );

  return (
    <div>
      <div className="page-header">
        <div>
          <h1>Team approvals</h1>
          <p className="page-subtitle">
            Decide pending requests from your {directReports.length} direct report
            {directReports.length === 1 ? "" : "s"}. Use My leave for your own requests.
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

      <section className="card" aria-labelledby="manager-queue-heading">
        <div className="card-header">
          <h2 id="manager-queue-heading">
            {viewMode === "pending" ? "Pending decisions" : "Decided requests"}
          </h2>
          {queuePage && (
            <span className="helper-text" style={{ margin: 0 }}>
              {queuePage.total} in scoped query
            </span>
          )}
        </div>

        <div className="segmented-tabs" role="tablist" aria-label="Approval queue view">
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "pending"}
            className={`segmented-tab ${viewMode === "pending" ? "segmented-tab-active" : ""}`}
            onClick={() => {
              setViewMode("pending");
              setPage(1);
            }}
          >
            Pending decisions
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={viewMode === "decided"}
            className={`segmented-tab ${viewMode === "decided" ? "segmented-tab-active" : ""}`}
            onClick={() => {
              setViewMode("decided");
              setPage(1);
            }}
          >
            Decided requests
          </button>
        </div>

        <div className="filter-row">
          <div className="field-group">
            <label htmlFor="mgr-filter-employee">Direct report</label>
            <select
              id="mgr-filter-employee"
              value={employeeFilter}
              onChange={(e) => {
                setEmployeeFilter(e.target.value ? Number(e.target.value) : "");
                setPage(1);
              }}
            >
              <option value="">All direct reports</option>
              {directReports.map((emp) => (
                <option key={emp.id} value={emp.id}>
                  {emp.name}
                </option>
              ))}
            </select>
          </div>

          {viewMode === "decided" && (
            <div className="field-group">
              <label htmlFor="mgr-filter-status">Status</label>
              <select
                id="mgr-filter-status"
                value={decidedStatus}
                onChange={(e) => {
                  setDecidedStatus(e.target.value as LeaveStatus | "");
                  setPage(1);
                }}
              >
                <option value="">All decided</option>
                <option value="APPROVED">Approved</option>
                <option value="REJECTED">Rejected</option>
                <option value="CANCELLED">Cancelled</option>
              </select>
            </div>
          )}

          <div className="field-group">
            <label htmlFor="mgr-filter-from">From date</label>
            <input
              id="mgr-filter-from"
              type="date"
              value={dateFrom}
              onChange={(e) => {
                setDateFrom(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div className="field-group">
            <label htmlFor="mgr-filter-to">To date</label>
            <input
              id="mgr-filter-to"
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
                setDecidedStatus("");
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

        {queueError && (
          <AlertBanner
            kind="error"
            message={queueError}
            onDismiss={() => void loadQueue()}
            actionLabel="Retry"
          />
        )}

        {queueLoading && !queuePage ? (
          <div className="loading-state" role="status">
            Loading team requests...
          </div>
        ) : !queueError && queueItems.length === 0 ? (
          <div className="empty-state">
            {hasFilters
              ? "No direct-report requests match the current filters."
              : viewMode === "pending"
                ? "No pending requests await your decision."
                : "No decided requests found for your direct reports."}
          </div>
        ) : (
          queuePage && (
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
                    {queueItems.map((req) => {
                      const empName =
                        employeeNames.get(req.employee_id) ?? `Employee #${req.employee_id}`;
                      const typeName =
                        leaveTypeNames.get(req.leave_type_id) ?? `Type #${req.leave_type_id}`;
                      const isExpanded = expandedId === req.id;
                      const isPending = req.status === "PENDING";

                      return (
                        <Fragment key={req.id}>
                          <tr>
                            <td>
                              <strong>{empName}</strong>
                            </td>
                            <td>{formatDateRange(req.start_date, req.end_date)}</td>
                            <td>{typeName}</td>
                            <td>{formatWorkingDays(req.chargeable_days)}</td>
                            <td>
                              <StatusBadge value={req.status} />
                            </td>
                            <td>
                              <div className="actions-cell">
                                {isPending && (
                                  <>
                                    <button
                                      type="button"
                                      className="btn btn-primary btn-sm"
                                      disabled={busyDecision}
                                      onClick={() =>
                                        setConfirmDecision({ request: req, action: "approve" })
                                      }
                                    >
                                      Approve
                                    </button>
                                    <button
                                      type="button"
                                      className="btn btn-danger btn-sm"
                                      disabled={busyDecision}
                                      onClick={() =>
                                        setConfirmDecision({ request: req, action: "reject" })
                                      }
                                    >
                                      Reject
                                    </button>
                                  </>
                                )}
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  aria-expanded={isExpanded}
                                  onClick={() =>
                                    setExpandedId(isExpanded ? null : req.id)
                                  }
                                >
                                  {isExpanded ? "Hide note" : "More"}
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  disabled={detailLoadingId === req.id}
                                  onClick={() => void handleViewDetail(req.id)}
                                >
                                  {detailLoadingId === req.id ? "Loading..." : "Details"}
                                </button>
                              </div>
                            </td>
                          </tr>
                          {isExpanded && (
                            <tr className="expand-row">
                              <td colSpan={6}>
                                <div>
                                  <strong>Reason:</strong> {req.reason ?? "No reason provided"} ·{" "}
                                  <strong>Submitted:</strong> {formatTimestamp(req.created_at)}
                                </div>
                                <div className="pill-list">
                                  {req.work_dates.map((d) => (
                                    <span key={d} className="date-pill">
                                      {formatDate(d)}
                                    </span>
                                  ))}
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className="mobile-card-list">
                {queueItems.map((req) => {
                  const empName =
                    employeeNames.get(req.employee_id) ?? `Employee #${req.employee_id}`;
                  const typeName =
                    leaveTypeNames.get(req.leave_type_id) ?? `Type #${req.leave_type_id}`;
                  const isPending = req.status === "PENDING";

                  return (
                    <article key={req.id} className="mobile-request-card">
                      <div className="mobile-request-top">
                        <span className="mobile-request-dates">{empName}</span>
                        <StatusBadge value={req.status} />
                      </div>
                      <div className="mobile-request-meta">
                        <strong>{formatDateRange(req.start_date, req.end_date)}</strong> ·{" "}
                        {typeName} · {formatWorkingDays(req.chargeable_days)}
                      </div>
                      <div className="actions-cell">
                        {isPending && (
                          <>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={busyDecision}
                              onClick={() =>
                                setConfirmDecision({ request: req, action: "approve" })
                              }
                            >
                              Approve
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger btn-sm"
                              disabled={busyDecision}
                              onClick={() =>
                                setConfirmDecision({ request: req, action: "reject" })
                              }
                            >
                              Reject
                            </button>
                          </>
                        )}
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
                  );
                })}
              </div>

              <PaginationControls
                page={queuePage.page}
                pages={queuePage.pages}
                total={queuePage.total}
                pageSize={queuePage.page_size}
                disabled={queueLoading}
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

      {directReports.length > 0 && (
        <section className="card" aria-labelledby="mgr-balance-picker">
          <div className="card-header">
            <h2 id="mgr-balance-picker">Direct report balance</h2>
            <div className="year-controls">
              <label htmlFor="mgr-balance-employee">Employee</label>
              <select
                id="mgr-balance-employee"
                value={balanceEmployeeId}
                onChange={(e) => setBalanceEmployeeId(Number(e.target.value))}
              >
                {directReports.map((emp) => (
                  <option key={emp.id} value={emp.id}>
                    {emp.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <BalancesCard
            title={`${employeeNames.get(balanceEmployeeId) ?? "Employee"} balances`}
            year={balanceYear}
            items={balances}
            loading={balancesLoading}
            error={balancesError}
            onYearChange={setBalanceYear}
            onRetry={() => void loadSelectedBalances()}
          />
        </section>
      )}

      <LeaveRequestDetailModal
        open={detailOpen}
        token={token}
        actor={actor}
        request={selectedDetail}
        leaveTypes={leaveTypes}
        employeeNames={employeeNames}
        allowManagerActions
        onUnauthorized={onUnauthorized}
        onMutated={async (updated, resultNotice) => {
          setNotice(resultNotice);
          let targetEmp = balanceEmployeeId;
          let targetYr = balanceYear;
          if (updated) {
            targetEmp = updated.employee_id;
            const parsedYr = Number(
              (updated.work_dates[0] ?? updated.start_date).slice(0, 4),
            );
            if (!Number.isNaN(parsedYr)) {
              targetYr = parsedYr;
              setBalanceYear(parsedYr);
            }
            setBalanceEmployeeId(updated.employee_id);
          }
          await refreshAfterAction(
            updated?.id ?? selectedDetail?.id,
            targetEmp,
            targetYr,
          );
        }}
        onClose={() => setDetailOpen(false)}
      />

      <ConfirmDialog
        open={confirmDecision !== null}
        title={
          confirmDecision?.action === "approve"
            ? "Approve leave request"
            : "Reject leave request"
        }
        message={
          confirmDecision
            ? `${confirmDecision.action === "approve" ? "Approve" : "Reject"} ${employeeNames.get(confirmDecision.request.employee_id) ?? `Employee #${confirmDecision.request.employee_id}`}'s ${formatWorkingDays(confirmDecision.request.chargeable_days)}, ${formatDateRange(confirmDecision.request.start_date, confirmDecision.request.end_date)}?`
            : ""
        }
        confirmLabel={confirmDecision?.action === "approve" ? "Approve" : "Reject"}
        tone={confirmDecision?.action === "reject" ? "danger" : "primary"}
        busy={busyDecision}
        onConfirm={() => void executeDecision()}
        onCancel={() => setConfirmDecision(null)}
      />
    </div>
  );
}
