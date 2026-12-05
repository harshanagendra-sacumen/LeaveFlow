"""core tables

Revision ID: 0001_core
Revises:
Create Date: 2026-12-05 13:03:39.814362

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0001_core"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the seven core LeaveFlow tables, constraints, and indexes."""
    op.create_table(
        "employees",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=False, start=1000),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("manager_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "email = lower(btrim(email))",
            name="ck_employees_email_normalized",
        ),
        sa.CheckConstraint(
            "role IN ('employee', 'manager', 'hr')",
            name="ck_employees_role",
        ),
        sa.CheckConstraint(
            "manager_id IS NULL OR manager_id <> id",
            name="ck_employees_no_self_manager",
        ),
        sa.ForeignKeyConstraint(
            ["manager_id"],
            ["employees.id"],
            name="fk_employees_manager_id",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_employees"),
        sa.UniqueConstraint("email", name="uq_employees_email"),
    )
    op.create_index(
        "ix_employees_manager_id",
        "employees",
        ["manager_id"],
        unique=False,
    )

    op.create_table(
        "api_tokens",
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("employee_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name="fk_api_tokens_employee_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("token_hash", name="pk_api_tokens"),
    )
    op.create_index(
        "ix_api_tokens_employee_id",
        "api_tokens",
        ["employee_id"],
        unique=False,
    )

    op.create_table(
        "leave_types",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=False, start=1000),
            nullable=False,
        ),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("yearly_allowance", sa.Integer(), nullable=False),
        sa.Column(
            "active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "yearly_allowance >= 0",
            name="ck_leave_types_yearly_allowance",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_leave_types"),
        sa.UniqueConstraint("code", name="uq_leave_types_code"),
    )

    op.create_table(
        "holidays",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("day", name="pk_holidays"),
    )

    op.create_table(
        "leave_requests",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=False),
            nullable=False,
        ),
        sa.Column("employee_id", sa.BigInteger(), nullable=False),
        sa.Column("leave_type_id", sa.BigInteger(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("acted_by", sa.BigInteger(), nullable=True),
        sa.Column("acted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "end_date >= start_date",
            name="ck_leave_requests_dates",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="ck_leave_requests_status",
        ),
        sa.CheckConstraint(
            "(status = 'PENDING' AND acted_by IS NULL AND acted_at IS NULL) OR "
            "(status IN ('APPROVED', 'REJECTED', 'CANCELLED') "
            "AND acted_by IS NOT NULL AND acted_at IS NOT NULL)",
            name="ck_leave_requests_actor_time",
        ),
        sa.ForeignKeyConstraint(
            ["acted_by"],
            ["employees.id"],
            name="fk_leave_requests_acted_by",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name="fk_leave_requests_employee_id",
        ),
        sa.ForeignKeyConstraint(
            ["leave_type_id"],
            ["leave_types.id"],
            name="fk_leave_requests_leave_type_id",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_leave_requests"),
    )
    op.create_index(
        "ix_leave_requests_employee_created_id",
        "leave_requests",
        ["employee_id", sa.literal_column("created_at DESC"), sa.literal_column("id DESC")],
        unique=False,
    )
    op.create_index(
        "ix_leave_requests_created_id",
        "leave_requests",
        [sa.literal_column("created_at DESC"), sa.literal_column("id DESC")],
        unique=False,
    )

    op.create_table(
        "request_workdays",
        sa.Column("request_id", sa.BigInteger(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["leave_requests.id"],
            name="fk_request_workdays_request_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "request_id",
            "work_date",
            name="pk_request_workdays",
        ),
    )

    op.create_table(
        "balances",
        sa.Column("employee_id", sa.BigInteger(), nullable=False),
        sa.Column("leave_type_id", sa.BigInteger(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("allowance", sa.Integer(), nullable=False),
        sa.Column("remaining", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "allowance >= 0 AND remaining BETWEEN 0 AND allowance",
            name="ck_balances_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name="fk_balances_employee_id",
        ),
        sa.ForeignKeyConstraint(
            ["leave_type_id"],
            ["leave_types.id"],
            name="fk_balances_leave_type_id",
        ),
        sa.PrimaryKeyConstraint(
            "employee_id",
            "leave_type_id",
            "year",
            name="pk_balances",
        ),
    )


def downgrade() -> None:
    """Drop the seven core LeaveFlow tables and indexes."""
    op.drop_table("balances")
    op.drop_table("request_workdays")
    op.drop_index("ix_leave_requests_created_id", table_name="leave_requests")
    op.drop_index("ix_leave_requests_employee_created_id", table_name="leave_requests")
    op.drop_table("leave_requests")
    op.drop_table("holidays")
    op.drop_table("leave_types")
    op.drop_index("ix_api_tokens_employee_id", table_name="api_tokens")
    op.drop_table("api_tokens")
    op.drop_index("ix_employees_manager_id", table_name="employees")
    op.drop_table("employees")
