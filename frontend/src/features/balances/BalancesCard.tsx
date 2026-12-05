import type { BalanceItemResponse } from "../../api/types";
import { AlertBanner } from "../../components/AlertBanner";
import { StatusBadge } from "../../components/StatusBadge";

const YEAR_OPTIONS = [2025, 2026, 2027, 2028, 2029];

interface BalancesCardProps {
  title?: string;
  year: number;
  items: BalanceItemResponse[];
  loading: boolean;
  error: string | null;
  onYearChange: (year: number) => void;
  onRetry: () => void;
}

export function BalancesCard({
  title = "Leave balances",
  year,
  items,
  loading,
  error,
  onYearChange,
  onRetry,
}: BalancesCardProps) {
  const options = YEAR_OPTIONS.includes(year)
    ? YEAR_OPTIONS
    : [...YEAR_OPTIONS, year].sort((a, b) => a - b);

  return (
    <section className="card" aria-labelledby="balances-heading">
      <div className="card-header">
        <h2 id="balances-heading">{title}</h2>
        <div className="year-controls">
          <label htmlFor="balance-year-select">Year</label>
          <select
            id="balance-year-select"
            value={year}
            onChange={(e) => onYearChange(Number(e.target.value))}
            disabled={loading}
          >
            {options.map((yr) => (
              <option key={yr} value={yr}>
                {yr}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={loading}
            onClick={onRetry}
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {error && (
        <AlertBanner
          kind="error"
          message={error}
          onDismiss={onRetry}
          actionLabel="Retry"
        />
      )}

      {loading && items.length === 0 ? (
        <div className="loading-state" role="status">
          Loading {year} leave balances...
        </div>
      ) : !error && items.length === 0 ? (
        <div className="empty-state">
          No leave balances are configured for {year}.
        </div>
      ) : (
        !error && (
          <div className="balance-grid">
            {items.map((item) => {
              const used = item.allowance - item.remaining;
              const pct =
                item.allowance > 0
                  ? Math.min(100, Math.max(0, (item.remaining / item.allowance) * 100))
                  : 0;
              return (
                <article
                  key={item.leave_type_id}
                  className="balance-tile"
                  aria-label={`${item.leave_type_name} balance`}
                >
                  <div className="balance-tile-head">
                    <span className="balance-tile-name">{item.leave_type_name}</span>
                    {!item.active && <StatusBadge value="Retired" />}
                  </div>
                  <div className="balance-human">
                    {item.remaining} of {item.allowance}{" "}
                    {item.allowance === 1 ? "day" : "days"} remaining
                  </div>
                  <div className="balance-meter" aria-hidden="true">
                    <div
                      className="balance-meter-fill"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <div className="balance-meta">
                    {used} used · <code>{item.leave_type_code}</code>
                  </div>
                </article>
              );
            })}
          </div>
        )
      )}
    </section>
  );
}
