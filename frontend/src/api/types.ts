export type Role = "employee" | "manager" | "hr";

export type LeaveStatus = "PENDING" | "APPROVED" | "REJECTED" | "CANCELLED";

export interface ErrorResponse {
  code: string;
  message: string;
}

export interface EmployeeResponse {
  id: number;
  name: string;
  email: string;
  role: Role;
  manager_id: number | null;
  active: boolean;
}

export interface EmployeeCreateRequest {
  name: string;
  email: string;
  role: Role;
  manager_id?: number | null;
  active?: boolean;
}

export interface EmployeeUpdateRequest {
  name?: string;
  email?: string;
  role?: Role;
  manager_id?: number | null;
  active?: boolean;
}

export interface LeaveTypeResponse {
  id: number;
  code: string;
  name: string;
  yearly_allowance: number;
  active: boolean;
}

export interface LeaveTypeCreateRequest {
  code: string;
  name: string;
  yearly_allowance: number;
  active?: boolean;
}

export interface LeaveTypeUpdateRequest {
  code?: string;
  name?: string;
  yearly_allowance?: number;
  active?: boolean;
}

export interface HolidayResponse {
  day: string;
  label: string;
}

export interface HolidayCreateRequest {
  day: string;
  label: string;
}

export interface HolidayUpdateRequest {
  label: string;
}

export interface BalanceItemResponse {
  leave_type_id: number;
  leave_type_code: string;
  leave_type_name: string;
  year: number;
  allowance: number;
  remaining: number;
  active: boolean;
}

export interface EmployeeBalancesResponse {
  employee_id: number;
  year: number;
  items: BalanceItemResponse[];
}

export interface LeaveRequestResponse {
  id: number;
  employee_id: number;
  leave_type_id: number;
  start_date: string;
  end_date: string;
  reason: string | null;
  status: LeaveStatus;
  created_at: string;
  acted_by: number | null;
  acted_at: string | null;
  chargeable_days: number;
  work_dates: string[];
}

export interface LeaveRequestListResponse {
  items: LeaveRequestResponse[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface LeaveRequestCreateRequest {
  leave_type_id: number;
  start_date: string;
  end_date: string;
  reason?: string | null;
}

export interface LeaveRequestUpdateRequest {
  leave_type_id?: number;
  start_date?: string;
  end_date?: string;
  reason?: string | null;
}

export interface LeaveRequestFilters {
  status?: LeaveStatus | "";
  employee_id?: number | "";
  date_from?: string;
  date_to?: string;
  page?: number;
  page_size?: number;
}

export type AgentWorkspace = "employee" | "manager" | "hr";

export type AgentTurnKind =
  | "answer"
  | "needs_input"
  | "needs_confirmation"
  | "denied"
  | "unavailable";

export interface ConversationResponse {
  conversation_id: string;
  workspace: AgentWorkspace;
  actor_id: number;
  role: Role;
  expires_at: string;
  provider_mode?: "openrouter" | "scripted";
  model_name?: string | null;
}

export interface AgentChoice {
  choice_id: string;
  label: string;
  value: Record<string, unknown>;
}

export interface AgentActionPreview {
  action_id: string;
  action_type: string;
  summary: string;
  target: Record<string, unknown>;
  effects: string[];
  expires_at: string;
  choices: string[];
}

export interface AgentTurnResponse {
  kind: AgentTurnKind;
  conversation_id: string;
  turn_id: string;
  message: string;
  choices: AgentChoice[];
  action: AgentActionPreview | null;
  data: Record<string, unknown> | null;
}

export interface ActionConfirmResponse {
  action_id: string;
  status: string;
  message: string;
  receipt: Record<string, unknown> | null;
  error: ErrorResponse | null;
}

export interface ActionDismissResponse {
  action_id: string;
  status: "dismissed";
  message: string;
}
