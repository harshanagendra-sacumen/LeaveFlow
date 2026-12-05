import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  getMe,
  listEmployees,
  listHolidays,
  listLeaveTypes,
} from "./api/client";
import type {
  EmployeeResponse,
  HolidayResponse,
  LeaveTypeResponse,
  Role,
} from "./api/types";
import { AlertBanner } from "./components/AlertBanner";
import { StatusBadge } from "./components/StatusBadge";
import {
  HrAllRequestsView,
  HrEmployeesView,
  HrHolidaysView,
  HrLeaveTypesView,
} from "./features/hr/HrAdminWorkspace";
import { AssistantWorkspace } from "./features/agent/AssistantWorkspace";
import { EmployeeLeaveWorkspace } from "./features/leave/EmployeeLeaveWorkspace";
import { ManagerQueueWorkspace } from "./features/manager/ManagerQueueWorkspace";

type WorkspaceNav =
  | "my-leave"
  | "assistant"
  | "team-approvals"
  | "hr-employees"
  | "hr-leave-types"
  | "hr-holidays"
  | "hr-all-requests";

const TOKEN_STORAGE_KEY = "leaveflow.session.token";
const TAB_STORAGE_KEY = "leaveflow.session.tab";

function readSessionValue(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeSessionValue(key: string, value: string): void {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // Ignore restricted storage environments
  }
}

function removeSessionValue(key: string): void {
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // Ignore restricted storage environments
  }
}

function defaultNavForRole(role: Role): WorkspaceNav {
  if (role === "manager") return "team-approvals";
  if (role === "hr") return "hr-all-requests";
  return "my-leave";
}

function resolveNavForRole(role: Role, candidate: string | null): WorkspaceNav {
  if (candidate === "my-leave") return "my-leave";
  if (candidate === "assistant") return "assistant";
  if (candidate === "team-approvals" && role === "manager") return "team-approvals";
  if (
    role === "hr" &&
    (candidate === "hr-employees" ||
      candidate === "hr-leave-types" ||
      candidate === "hr-holidays" ||
      candidate === "hr-all-requests")
  ) {
    return candidate;
  }
  return defaultNavForRole(role);
}

const NAV_TITLES: Record<WorkspaceNav, string> = {
  "my-leave": "My leave",
  assistant: "AI Assistant",
  "team-approvals": "Team approvals",
  "hr-employees": "Employees",
  "hr-leave-types": "Leave types",
  "hr-holidays": "Holidays",
  "hr-all-requests": "All leave requests",
};

export function App() {
  const [token, setToken] = useState<string | null>(() =>
    readSessionValue(TOKEN_STORAGE_KEY),
  );
  const [tokenInput, setTokenInput] = useState("");
  const [showToken, setShowToken] = useState(false);

  const [actor, setActor] = useState<EmployeeResponse | null>(null);
  const [authLoading, setAuthLoading] = useState(false);
  const [restoringSession, setRestoringSession] = useState<boolean>(
    () => readSessionValue(TOKEN_STORAGE_KEY) !== null,
  );
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  const [activeNav, setActiveNav] = useState<WorkspaceNav>("my-leave");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const drawerButtonRef = useRef<HTMLButtonElement | null>(null);

  const [employees, setEmployees] = useState<EmployeeResponse[]>([]);
  const [leaveTypes, setLeaveTypes] = useState<LeaveTypeResponse[]>([]);
  const [holidays, setHolidays] = useState<HolidayResponse[]>([]);
  const [refLoading, setRefLoading] = useState(false);
  const [refError, setRefError] = useState<string | null>(null);

  const signOut = useCallback((reason?: string) => {
    removeSessionValue(TOKEN_STORAGE_KEY);
    removeSessionValue(TAB_STORAGE_KEY);
    setToken(null);
    setActor(null);
    setRestoringSession(false);
    setRestoreError(null);
    setDrawerOpen(false);
    setEmployees([]);
    setLeaveTypes([]);
    setHolidays([]);
    setRefError(null);
    setActiveNav("my-leave");
    setAuthError(reason ?? null);
  }, []);

  const handleUnauthorized = useCallback(() => {
    signOut("Your session token is invalid or expired (401). Please sign in again.");
  }, [signOut]);

  const selectNav = useCallback((nextNav: WorkspaceNav) => {
    setActiveNav(nextNav);
    writeSessionValue(TAB_STORAGE_KEY, nextNav);
    setDrawerOpen(false);
  }, []);

  const restoreActorFromToken = useCallback(
    async (savedToken: string, signal?: AbortSignal) => {
      setRestoringSession(true);
      setRestoreError(null);
      try {
        const me = await getMe(savedToken, signal);
        setActor(me);
        const restored = resolveNavForRole(
          me.role,
          readSessionValue(TAB_STORAGE_KEY),
        );
        setActiveNav(restored);
        writeSessionValue(TAB_STORAGE_KEY, restored);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          signOut(
            "Your saved session token is invalid or expired (401). Please sign in again.",
          );
          return;
        }
        setRestoreError(
          err instanceof Error
            ? err.message
            : "Unable to restore session. Check that the backend is running.",
        );
      } finally {
        setRestoringSession(false);
      }
    },
    [signOut],
  );

  useEffect(() => {
    if (!token || actor) return;
    const controller = new AbortController();
    void restoreActorFromToken(token, controller.signal);
    return () => controller.abort();
  }, [token, actor, restoreActorFromToken]);

  useEffect(() => {
    if (!drawerOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDrawerOpen(false);
        drawerButtonRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [drawerOpen]);

  const loadReferenceData = useCallback(
    async (activeToken: string, signal?: AbortSignal) => {
      setRefLoading(true);
      setRefError(null);
      try {
        const [empList, typeList, holidayList] = await Promise.all([
          listEmployees(activeToken, signal),
          listLeaveTypes(activeToken, signal),
          listHolidays(activeToken, signal),
        ]);
        setEmployees(empList);
        setLeaveTypes(typeList);
        setHolidays(holidayList);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
          return;
        }
        setRefError(
          err instanceof Error ? err.message : "Failed to load directory and policies.",
        );
      } finally {
        setRefLoading(false);
      }
    },
    [handleUnauthorized],
  );

  useEffect(() => {
    if (!token || !actor) return;
    const controller = new AbortController();
    void loadReferenceData(token, controller.signal);
    return () => controller.abort();
  }, [token, actor, loadReferenceData]);

  async function handleSignIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = tokenInput.trim();
    if (!trimmed) {
      setAuthError("Please paste an operator-issued bearer token.");
      return;
    }

    setAuthLoading(true);
    setAuthError(null);
    setRestoreError(null);
    try {
      const me = await getMe(trimmed);
      const initial = defaultNavForRole(me.role);
      writeSessionValue(TOKEN_STORAGE_KEY, trimmed);
      writeSessionValue(TAB_STORAGE_KEY, initial);
      setToken(trimmed);
      setActor(me);
      setTokenInput("");
      setActiveNav(initial);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAuthError(
          `${err.message} (HTTP 401). Verify the token and that the employee is active.`,
        );
      } else if (err instanceof Error) {
        setAuthError(err.message);
      } else {
        setAuthError("Authentication failed.");
      }
    } finally {
      setAuthLoading(false);
    }
  }

  const employeeNames = useMemo(
    () => new Map(employees.map((e) => [e.id, e.name])),
    [employees],
  );

  function renderNavItems() {
    if (!actor) return null;
    return (
      <nav className="sidebar-nav" aria-label="Primary navigation">
        <div className="nav-section-label">Personal</div>
        <button
          type="button"
          className={`nav-item ${activeNav === "my-leave" ? "nav-item-active" : ""}`}
          aria-current={activeNav === "my-leave" ? "page" : undefined}
          onClick={() => selectNav("my-leave")}
        >
          My leave
        </button>
        <button
          type="button"
          className={`nav-item ${activeNav === "assistant" ? "nav-item-active" : ""}`}
          aria-current={activeNav === "assistant" ? "page" : undefined}
          onClick={() => selectNav("assistant")}
        >
          AI Assistant
        </button>

        {actor.role === "manager" && (
          <>
            <div className="nav-section-label">Management</div>
            <button
              type="button"
              className={`nav-item ${activeNav === "team-approvals" ? "nav-item-active" : ""}`}
              aria-current={activeNav === "team-approvals" ? "page" : undefined}
              onClick={() => selectNav("team-approvals")}
            >
              Team approvals
            </button>
          </>
        )}

        {actor.role === "hr" && (
          <>
            <div className="nav-section-label">HR administration</div>
            <button
              type="button"
              className={`nav-item ${activeNav === "hr-all-requests" ? "nav-item-active" : ""}`}
              aria-current={activeNav === "hr-all-requests" ? "page" : undefined}
              onClick={() => selectNav("hr-all-requests")}
            >
              All leave requests
            </button>
            <button
              type="button"
              className={`nav-item ${activeNav === "hr-employees" ? "nav-item-active" : ""}`}
              aria-current={activeNav === "hr-employees" ? "page" : undefined}
              onClick={() => selectNav("hr-employees")}
            >
              Employees
            </button>
            <button
              type="button"
              className={`nav-item ${activeNav === "hr-leave-types" ? "nav-item-active" : ""}`}
              aria-current={activeNav === "hr-leave-types" ? "page" : undefined}
              onClick={() => selectNav("hr-leave-types")}
            >
              Leave types
            </button>
            <button
              type="button"
              className={`nav-item ${activeNav === "hr-holidays" ? "nav-item-active" : ""}`}
              aria-current={activeNav === "hr-holidays" ? "page" : undefined}
              onClick={() => selectNav("hr-holidays")}
            >
              Holidays
            </button>
          </>
        )}
      </nav>
    );
  }

  function renderSidebarFooter() {
    if (!actor) return null;
    return (
      <div className="sidebar-footer">
        <div className="user-chip">
          <div className="user-chip-name">
            <span>{actor.name}</span>
            <StatusBadge value={actor.role} />
          </div>
          <span className="user-chip-email">{actor.email}</span>
        </div>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => signOut()}
        >
          Sign out
        </button>
      </div>
    );
  }

  if (token && !actor) {
    return (
      <main className="auth-shell">
        <section className="auth-card" aria-labelledby="restore-heading">
          <div className="brand-mark" style={{ marginBottom: "1rem" }}>
            <span className="brand-dot" aria-hidden="true" />
            <span>LeaveFlow</span>
          </div>
          <h1 id="restore-heading" style={{ fontSize: "1.25rem", marginTop: 0 }}>
            Restoring session
          </h1>
          {restoreError ? (
            <>
              <AlertBanner kind="error" message={restoreError} />
              <div className="dialog-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={restoringSession}
                  onClick={() => void restoreActorFromToken(token)}
                >
                  Retry
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => signOut()}
                >
                  Sign out
                </button>
              </div>
            </>
          ) : (
            <div className="loading-state" role="status">
              Verifying saved session...
            </div>
          )}
        </section>
      </main>
    );
  }

  if (!actor || !token) {
    return (
      <main className="auth-shell">
        <section className="auth-card" aria-labelledby="signin-heading">
          <div className="brand-mark" style={{ marginBottom: "0.75rem" }}>
            <span className="brand-dot" aria-hidden="true" />
            <span>LeaveFlow</span>
          </div>
          <h1 id="signin-heading" style={{ fontSize: "1.35rem", margin: "0 0 0.35rem" }}>
            Sign in with demo token
          </h1>
          <p className="helper-text" style={{ marginBottom: "1.1rem" }}>
            Enter an operator-issued bearer token to open your workspace.
          </p>

          {authError && (
            <AlertBanner
              kind="error"
              message={authError}
              onDismiss={() => setAuthError(null)}
            />
          )}

          <form onSubmit={handleSignIn}>
            <div className="field-group">
              <label htmlFor="bearer-token-input">Bearer token</label>
              <input
                id="bearer-token-input"
                type={showToken ? "text" : "password"}
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                placeholder="Paste operator-issued token"
                autoComplete="off"
                disabled={authLoading}
              />
            </div>

            <div className="actions-cell">
              <button
                type="submit"
                className="btn btn-primary"
                disabled={authLoading}
              >
                {authLoading ? "Verifying..." : "Sign in"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setShowToken((prev) => !prev)}
                disabled={authLoading}
              >
                {showToken ? "Hide token" : "Show token"}
              </button>
            </div>
          </form>

          <p className="helper-text" style={{ marginTop: "1.1rem" }}>
            Issue a token:{" "}
            <code>
              uv run --env-file .env python -m app.admin issue-token --employee-id 11
            </code>
          </p>
        </section>
      </main>
    );
  }

  return (
    <div className="app-layout">
      <header className="mobile-topbar">
        <div className="mobile-topbar-left">
          <button
            ref={drawerButtonRef}
            type="button"
            className="btn-icon"
            aria-label="Open navigation menu"
            aria-expanded={drawerOpen}
            aria-controls="mobile-nav-drawer"
            onClick={() => setDrawerOpen(true)}
          >
            ☰
          </button>
          <span className="mobile-page-title">{NAV_TITLES[activeNav]}</span>
        </div>
        <StatusBadge value={actor.role} />
      </header>

      <aside className="sidebar" aria-label="Workspace sidebar">
        <div>
          <div className="sidebar-brand">
            <span className="brand-mark">
              <span className="brand-dot" aria-hidden="true" />
              <span>LeaveFlow</span>
            </span>
          </div>
          {renderNavItems()}
        </div>
        {renderSidebarFooter()}
      </aside>

      {drawerOpen && (
        <div
          className="drawer-backdrop"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              setDrawerOpen(false);
              drawerButtonRef.current?.focus();
            }
          }}
        >
          <div
            id="mobile-nav-drawer"
            className="drawer-panel"
            role="dialog"
            aria-modal="true"
            aria-label="Navigation menu"
          >
            <div>
              <div className="sidebar-brand">
                <span className="brand-mark">
                  <span className="brand-dot" aria-hidden="true" />
                  <span>LeaveFlow</span>
                </span>
                <button
                  type="button"
                  className="btn-icon"
                  aria-label="Close navigation menu"
                  onClick={() => {
                    setDrawerOpen(false);
                    drawerButtonRef.current?.focus();
                  }}
                >
                  ✕
                </button>
              </div>
              {renderNavItems()}
            </div>
            {renderSidebarFooter()}
          </div>
        </div>
      )}

      <main className="main-content">
        <div className="content-container">
          {refError && (
            <AlertBanner
              kind="error"
              message={refError}
              onDismiss={() => void loadReferenceData(token)}
              actionLabel="Retry"
            />
          )}

          {refLoading && leaveTypes.length === 0 ? (
            <div className="loading-state" role="status">
              Loading workspace data...
            </div>
          ) : (
            <>
              {activeNav === "my-leave" && (
                <EmployeeLeaveWorkspace
                  token={token}
                  actor={actor}
                  leaveTypes={leaveTypes}
                  holidays={holidays}
                  employeeNames={employeeNames}
                  onUnauthorized={handleUnauthorized}
                />
              )}
              {activeNav === "assistant" && (
                <AssistantWorkspace
                  token={token}
                  actor={actor}
                  onUnauthorized={handleUnauthorized}
                  onDomainMutation={() => void loadReferenceData(token)}
                />
              )}
              {activeNav === "team-approvals" && actor.role === "manager" && (
                <ManagerQueueWorkspace
                  token={token}
                  actor={actor}
                  employees={employees}
                  leaveTypes={leaveTypes}
                  onUnauthorized={handleUnauthorized}
                />
              )}
              {activeNav === "hr-all-requests" && actor.role === "hr" && (
                <HrAllRequestsView
                  token={token}
                  actor={actor}
                  employees={employees}
                  leaveTypes={leaveTypes}
                  onUnauthorized={handleUnauthorized}
                />
              )}
              {activeNav === "hr-employees" && actor.role === "hr" && (
                <HrEmployeesView
                  token={token}
                  employees={employees}
                  onRefreshDirectory={() => loadReferenceData(token)}
                  onUnauthorized={handleUnauthorized}
                />
              )}
              {activeNav === "hr-leave-types" && actor.role === "hr" && (
                <HrLeaveTypesView
                  token={token}
                  leaveTypes={leaveTypes}
                  onRefreshDirectory={() => loadReferenceData(token)}
                  onUnauthorized={handleUnauthorized}
                />
              )}
              {activeNav === "hr-holidays" && actor.role === "hr" && (
                <HrHolidaysView
                  token={token}
                  holidays={holidays}
                  onRefreshDirectory={() => loadReferenceData(token)}
                  onUnauthorized={handleUnauthorized}
                />
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
}

export default App;
