interface PaginationControlsProps {
  page: number;
  pages: number;
  total: number;
  pageSize: number;
  disabled?: boolean;
  onPageChange: (nextPage: number) => void;
  onPageSizeChange: (nextSize: number) => void;
}

export function PaginationControls({
  page,
  pages,
  total,
  pageSize,
  disabled = false,
  onPageChange,
  onPageSizeChange,
}: PaginationControlsProps) {
  const displayPages = Math.max(pages, 1);

  return (
    <div className="pagination-bar">
      <div className="pagination-meta">
        Showing page <strong>{page}</strong> of <strong>{displayPages}</strong> ·{" "}
        <strong>{total}</strong> total
      </div>
      <div className="pagination-actions">
        <label htmlFor="page-size-select" className="inline-label">
          Per page
        </label>
        <select
          id="page-size-select"
          value={pageSize}
          disabled={disabled}
          onChange={(e) => onPageSizeChange(Number(e.target.value))}
        >
          <option value={5}>5</option>
          <option value={10}>10</option>
          <option value={20}>20</option>
          <option value={50}>50</option>
        </select>
        <button
          type="button"
          className="btn btn-secondary"
          disabled={disabled || page <= 1}
          onClick={() => onPageChange(page - 1)}
        >
          Previous
        </button>
        <button
          type="button"
          className="btn btn-secondary"
          disabled={disabled || page >= pages}
          onClick={() => onPageChange(page + 1)}
        >
          Next
        </button>
      </div>
    </div>
  );
}
