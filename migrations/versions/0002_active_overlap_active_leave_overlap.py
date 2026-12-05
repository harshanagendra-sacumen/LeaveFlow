"""active leave overlap

Revision ID: 0002_active_overlap
Revises: 0001_core
Create Date: 2026-12-05 13:03:40.200335

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "0002_active_overlap"
down_revision: Union[str, Sequence[str], None] = "0001_core"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Install btree_gist and enforce non-overlapping active leave dates."""
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
    op.execute(
        """
        ALTER TABLE leave_requests
        ADD CONSTRAINT ex_leave_requests_active_dates
        EXCLUDE USING gist (
            employee_id WITH =,
            daterange(start_date, end_date, '[]') WITH &&
        )
        WHERE (status IN ('PENDING', 'APPROVED'));
        """
    )


def downgrade() -> None:
    """Drop the active-overlap exclusion constraint; keep extension managed by admin."""
    op.execute(
        "ALTER TABLE leave_requests DROP CONSTRAINT IF EXISTS ex_leave_requests_active_dates;"
    )
