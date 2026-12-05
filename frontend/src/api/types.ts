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
