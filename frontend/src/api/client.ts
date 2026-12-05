import type {
  ActionConfirmResponse,
  ActionDismissResponse,
  AgentTurnResponse,
  AgentWorkspace,
  ConversationResponse,
  EmployeeBalancesResponse,
  EmployeeCreateRequest,
  EmployeeResponse,
  EmployeeUpdateRequest,
  ErrorResponse,
  HolidayCreateRequest,
  HolidayResponse,
  HolidayUpdateRequest,
  LeaveRequestCreateRequest,
  LeaveRequestFilters,
  LeaveRequestListResponse,
  LeaveRequestResponse,
  LeaveRequestUpdateRequest,
  LeaveTypeCreateRequest,
  LeaveTypeResponse,
  LeaveTypeUpdateRequest,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fieldErrors: Record<string, string>;

  constructor(
    status: number,
    code: string,
    message: string,
    fieldErrors: Record<string, string> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fieldErrors = fieldErrors;
  }
}

interface FastApiValidationItem {
  loc?: Array<string | number>;
  msg?: string;
}

function parseErrorBody(status: number, text: string): ApiError {
  if (!text) {
    return new ApiError(status, "HTTP_ERROR", `Request failed with status ${status}`);
  }
  try {
    const parsed = JSON.parse(text) as
      | Partial<ErrorResponse>
      | { detail?: string | FastApiValidationItem[] };
    if (
      "code" in parsed &&
      typeof parsed.code === "string" &&
      "message" in parsed &&
      typeof parsed.message === "string"
    ) {
      return new ApiError(status, parsed.code, parsed.message);
    }
    if ("detail" in parsed && parsed.detail !== undefined) {
      if (typeof parsed.detail === "string") {
        return new ApiError(status, "HTTP_ERROR", parsed.detail);
      }
      if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
        const fieldErrors: Record<string, string> = {};
        const messages: string[] = [];
        for (const item of parsed.detail) {
          const msg = item.msg ?? "Invalid value";
          messages.push(msg);
          const loc = item.loc ?? [];
          const field = loc[loc.length - 1];
          if (typeof field === "string") {
            fieldErrors[field] = msg;
          }
        }
        return new ApiError(status, "VALIDATION_ERROR", messages.join("; "), fieldErrors);
      }
    }
  } catch {
    // Non-JSON error body
  }
  return new ApiError(status, "HTTP_ERROR", text.slice(0, 200));
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  token?: string;
  body?: unknown;
  signal?: AbortSignal;
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const { method = "GET", token, body, signal } = options;
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      0,
      "NETWORK_ERROR",
      "Unable to reach the LeaveFlow API service. Check that the backend is running.",
    );
  }

  if (!response.ok) {
    const errText = await response.text();
    throw parseErrorBody(response.status, errText);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const rawText = await response.text();
  if (!rawText) {
    return undefined as T;
  }
  return JSON.parse(rawText) as T;
}

export function getMe(
  token: string,
  signal?: AbortSignal,
): Promise<EmployeeResponse> {
  return apiRequest<EmployeeResponse>("/v1/me", { token, signal });
}

export function getMyManager(
  token: string,
  signal?: AbortSignal,
): Promise<EmployeeResponse | null> {
  return apiRequest<EmployeeResponse | null>("/v1/me/manager", { token, signal });
}

export function listEmployees(
  token: string,
  signal?: AbortSignal,
): Promise<EmployeeResponse[]> {
  return apiRequest<EmployeeResponse[]>("/v1/employees", { token, signal });
}

export function createEmployee(
  token: string,
  payload: EmployeeCreateRequest,
): Promise<EmployeeResponse> {
  return apiRequest<EmployeeResponse>("/v1/employees", {
    method: "POST",
    token,
    body: payload,
  });
}

export function updateEmployee(
  token: string,
  employeeId: number,
  payload: EmployeeUpdateRequest,
): Promise<EmployeeResponse> {
  return apiRequest<EmployeeResponse>(`/v1/employees/${employeeId}`, {
    method: "PATCH",
    token,
    body: payload,
  });
}

export function deactivateEmployee(
  token: string,
  employeeId: number,
): Promise<void> {
  return apiRequest<void>(`/v1/employees/${employeeId}`, {
    method: "DELETE",
    token,
  });
}

export function getEmployeeBalances(
  token: string,
  employeeId: number,
  year: number,
  signal?: AbortSignal,
): Promise<EmployeeBalancesResponse> {
  const params = new URLSearchParams({ year: String(year) });
  return apiRequest<EmployeeBalancesResponse>(
    `/v1/employees/${employeeId}/balances?${params.toString()}`,
    { token, signal },
  );
}

export function listLeaveTypes(
  token: string,
  signal?: AbortSignal,
): Promise<LeaveTypeResponse[]> {
  return apiRequest<LeaveTypeResponse[]>("/v1/leave-types", { token, signal });
}

export function createLeaveType(
  token: string,
  payload: LeaveTypeCreateRequest,
): Promise<LeaveTypeResponse> {
  return apiRequest<LeaveTypeResponse>("/v1/leave-types", {
    method: "POST",
    token,
    body: payload,
  });
}

export function updateLeaveType(
  token: string,
  leaveTypeId: number,
  payload: LeaveTypeUpdateRequest,
): Promise<LeaveTypeResponse> {
  return apiRequest<LeaveTypeResponse>(`/v1/leave-types/${leaveTypeId}`, {
    method: "PATCH",
    token,
    body: payload,
  });
}

export function retireLeaveType(
  token: string,
  leaveTypeId: number,
): Promise<void> {
  return apiRequest<void>(`/v1/leave-types/${leaveTypeId}`, {
    method: "DELETE",
    token,
  });
}

export function listHolidays(
  token: string,
  signal?: AbortSignal,
): Promise<HolidayResponse[]> {
  return apiRequest<HolidayResponse[]>("/v1/holidays", { token, signal });
}

export function createHoliday(
  token: string,
  payload: HolidayCreateRequest,
): Promise<HolidayResponse> {
  return apiRequest<HolidayResponse>("/v1/holidays", {
    method: "POST",
    token,
    body: payload,
  });
}

export function updateHoliday(
  token: string,
  day: string,
  payload: HolidayUpdateRequest,
): Promise<HolidayResponse> {
  return apiRequest<HolidayResponse>(`/v1/holidays/${encodeURIComponent(day)}`, {
    method: "PATCH",
    token,
    body: payload,
  });
}

export function deleteHoliday(token: string, day: string): Promise<void> {
  return apiRequest<void>(`/v1/holidays/${encodeURIComponent(day)}`, {
    method: "DELETE",
    token,
  });
}

export function listLeaveRequests(
  token: string,
  filters: LeaveRequestFilters = {},
  signal?: AbortSignal,
): Promise<LeaveRequestListResponse> {
  const params = new URLSearchParams();
  if (filters.status) {
    params.set("status", filters.status);
  }
  if (filters.employee_id !== undefined && filters.employee_id !== "") {
    params.set("employee_id", String(filters.employee_id));
  }
  if (filters.date_from) {
    params.set("date_from", filters.date_from);
  }
  if (filters.date_to) {
    params.set("date_to", filters.date_to);
  }
  if (filters.page !== undefined) {
    params.set("page", String(filters.page));
  }
  if (filters.page_size !== undefined) {
    params.set("page_size", String(filters.page_size));
  }
  const query = params.toString();
  return apiRequest<LeaveRequestListResponse>(
    query ? `/v1/leave-requests?${query}` : "/v1/leave-requests",
    { token, signal },
  );
}

export function getLeaveRequest(
  token: string,
  requestId: number,
  signal?: AbortSignal,
): Promise<LeaveRequestResponse> {
  return apiRequest<LeaveRequestResponse>(`/v1/leave-requests/${requestId}`, {
    token,
    signal,
  });
}

export function submitLeaveRequest(
  token: string,
  payload: LeaveRequestCreateRequest,
): Promise<LeaveRequestResponse> {
  return apiRequest<LeaveRequestResponse>("/v1/leave-requests", {
    method: "POST",
    token,
    body: payload,
  });
}

export function editLeaveRequest(
  token: string,
  requestId: number,
  payload: LeaveRequestUpdateRequest,
): Promise<LeaveRequestResponse> {
  return apiRequest<LeaveRequestResponse>(`/v1/leave-requests/${requestId}`, {
    method: "PATCH",
    token,
    body: payload,
  });
}

export function approveLeaveRequest(
  token: string,
  requestId: number,
): Promise<LeaveRequestResponse> {
  return apiRequest<LeaveRequestResponse>(
    `/v1/leave-requests/${requestId}/approve`,
    { method: "POST", token },
  );
}

export function rejectLeaveRequest(
  token: string,
  requestId: number,
): Promise<LeaveRequestResponse> {
  return apiRequest<LeaveRequestResponse>(
    `/v1/leave-requests/${requestId}/reject`,
    { method: "POST", token },
  );
}

export function cancelLeaveRequest(
  token: string,
  requestId: number,
): Promise<LeaveRequestResponse> {
  return apiRequest<LeaveRequestResponse>(
    `/v1/leave-requests/${requestId}/cancel`,
    { method: "POST", token },
  );
}

export function createAgentConversation(
  token: string,
  workspace?: AgentWorkspace,
): Promise<ConversationResponse> {
  return apiRequest<ConversationResponse>("/v1/agent/conversations", {
    method: "POST",
    token,
    body: workspace ? { workspace } : {},
  });
}

export function postAgentMessage(
  token: string,
  conversationId: string,
  payload: { message?: string; choice_id?: string; client_turn_id: string },
): Promise<AgentTurnResponse> {
  return apiRequest<AgentTurnResponse>(
    `/v1/agent/conversations/${conversationId}/messages`,
    {
      method: "POST",
      token,
      body: payload,
    },
  );
}

export function confirmAgentAction(
  token: string,
  actionId: string,
): Promise<ActionConfirmResponse> {
  return apiRequest<ActionConfirmResponse>(`/v1/agent/actions/${actionId}/confirm`, {
    method: "POST",
    token,
    body: {},
  });
}

export function dismissAgentAction(
  token: string,
  actionId: string,
): Promise<ActionDismissResponse> {
  return apiRequest<ActionDismissResponse>(`/v1/agent/actions/${actionId}/dismiss`, {
    method: "POST",
    token,
  });
}
