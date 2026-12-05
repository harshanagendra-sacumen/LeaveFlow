import type { LeaveStatus, Role } from "../api/types";
import { formatStatusLabel } from "../utils/format";

interface StatusBadgeProps {
  value: LeaveStatus | Role | "Active" | "Inactive" | "Retired";
}

export function StatusBadge({ value }: StatusBadgeProps) {
  let label: string = value;
  let variant = "badge-neutral";

  if (
    value === "PENDING" ||
    value === "APPROVED" ||
    value === "REJECTED" ||
    value === "CANCELLED"
  ) {
    label = formatStatusLabel(value);
    variant =
      value === "APPROVED"
        ? "badge-approved"
        : value === "REJECTED"
          ? "badge-rejected"
          : value === "CANCELLED"
            ? "badge-cancelled"
            : "badge-pending";
  } else if (value === "Active") {
    variant = "badge-approved";
  } else if (value === "Inactive" || value === "Retired") {
    variant = "badge-cancelled";
  } else if (value === "hr") {
    label = "HR";
    variant = "badge-role";
  } else if (value === "manager") {
    label = "Manager";
    variant = "badge-role";
  } else if (value === "employee") {
    label = "Employee";
    variant = "badge-role";
  }

  return <span className={`badge ${variant}`}>{label}</span>;
}
