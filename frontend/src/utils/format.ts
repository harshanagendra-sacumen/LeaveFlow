import type { LeaveStatus } from "../api/types";

const MONTHS_SHORT = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

interface ParsedDate {
  year: number;
  month: number; // 1-12
  day: number; // 1-31
}

export function parseIsoDate(isoDate: string): ParsedDate | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate.trim());
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return null;
  return { year, month, day };
}

/** Format YYYY-MM-DD as "15 Jan 2027" without timezone shifting. */
export function formatDate(isoDate: string): string {
  const parsed = parseIsoDate(isoDate);
  if (!parsed) return isoDate;
  return `${parsed.day} ${MONTHS_SHORT[parsed.month - 1]} ${parsed.year}`;
}

/** Format an inclusive date range cleanly, e.g. "15–19 Jan 2027". */
export function formatDateRange(startIso: string, endIso: string): string {
  const start = parseIsoDate(startIso);
  const end = parseIsoDate(endIso);
  if (!start || !end) return `${startIso} – ${endIso}`;
  if (startIso === endIso) return formatDate(startIso);
  if (start.year === end.year && start.month === end.month) {
    return `${start.day}–${end.day} ${MONTHS_SHORT[start.month - 1]} ${start.year}`;
  }
  if (start.year === end.year) {
    return `${start.day} ${MONTHS_SHORT[start.month - 1]} – ${end.day} ${MONTHS_SHORT[end.month - 1]} ${start.year}`;
  }
  return `${formatDate(startIso)} – ${formatDate(endIso)}`;
}

/** Format "2 working days" / "1 working day". */
export function formatWorkingDays(count: number): string {
  return `${count} working ${count === 1 ? "day" : "days"}`;
}

/** Format an instant (TIMESTAMPTZ) into readable local date + time. */
export function formatTimestamp(isoTimestamp: string): string {
  const dt = new Date(isoTimestamp);
  if (Number.isNaN(dt.getTime())) return isoTimestamp;
  const day = dt.getDate();
  const month = MONTHS_SHORT[dt.getMonth()];
  const year = dt.getFullYear();
  const hh = String(dt.getHours()).padStart(2, "0");
  const mm = String(dt.getMinutes()).padStart(2, "0");
  return `${day} ${month} ${year}, ${hh}:${mm}`;
}

/** Current local calendar year (YYYY). */
export function currentLocalYear(): number {
  return new Date().getFullYear();
}

/** Current local YYYY-MM-DD string. */
export function currentLocalIsoDate(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function formatStatusLabel(status: LeaveStatus): string {
  switch (status) {
    case "PENDING":
      return "Pending";
    case "APPROVED":
      return "Approved";
    case "REJECTED":
      return "Rejected";
    case "CANCELLED":
      return "Cancelled";
  }
}
