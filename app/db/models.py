"""SQLAlchemy 2.x declarative models for LeaveFlow."""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Text,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base with consistent constraint naming."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Employee(Base):
    """Organization employee, manager, or HR administrator."""

    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(start=1000),
        primary_key=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    manager_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_employees_manager_id"),
        nullable=True,
    )
    active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )

    manager: Mapped["Employee | None"] = relationship(
        remote_side=[id],
        foreign_keys=[manager_id],
    )

    __table_args__ = (
        UniqueConstraint("email", name="uq_employees_email"),
        CheckConstraint(
            "email = lower(btrim(email))",
            name="email_normalized",
        ),
        CheckConstraint(
            "role IN ('employee', 'manager', 'hr')",
            name="role",
        ),
        CheckConstraint(
            "manager_id IS NULL OR manager_id <> id",
            name="no_self_manager",
        ),
        Index("ix_employees_manager_id", "manager_id"),
    )


class ApiToken(Base):
    """Opaque bearer token digest bound to an employee."""

    __tablename__ = "api_tokens"

    token_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_api_tokens_employee_id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (Index("ix_api_tokens_employee_id", "employee_id"),)


class LeaveType(Base):
    """HR-configured leave category and default annual allowance."""

    __tablename__ = "leave_types"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(start=1000),
        primary_key=True,
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    yearly_allowance: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )

    __table_args__ = (
        UniqueConstraint("code", name="uq_leave_types_code"),
        CheckConstraint("yearly_allowance >= 0", name="yearly_allowance"),
    )


class Holiday(Base):
    """Organization-wide holiday date."""

    __tablename__ = "holidays"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)


class LeaveRequest(Base):
    """Leave request lifecycle row."""

    __tablename__ = "leave_requests"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_leave_requests_employee_id"),
        nullable=False,
    )
    leave_type_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("leave_types.id", name="fk_leave_requests_leave_type_id"),
        nullable=False,
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'PENDING'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    acted_by: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_leave_requests_acted_by"),
        nullable=True,
    )
    acted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    workdays: Mapped[list["RequestWorkday"]] = relationship(
        back_populates="request",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="dates"),
        CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')",
            name="status",
        ),
        CheckConstraint(
            "(status = 'PENDING' AND acted_by IS NULL AND acted_at IS NULL) OR "
            "(status IN ('APPROVED', 'REJECTED', 'CANCELLED') "
            "AND acted_by IS NOT NULL AND acted_at IS NOT NULL)",
            name="actor_time",
        ),
        Index(
            "ix_leave_requests_employee_created_id",
            "employee_id",
            desc("created_at"),
            desc("id"),
        ),
        Index(
            "ix_leave_requests_created_id",
            desc("created_at"),
            desc("id"),
        ),
    )


class RequestWorkday(Base):
    """Materialized chargeable workday belonging to a leave request."""

    __tablename__ = "request_workdays"

    request_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "leave_requests.id",
            name="fk_request_workdays_request_id",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    work_date: Mapped[date] = mapped_column(Date, primary_key=True)

    request: Mapped[LeaveRequest] = relationship(back_populates="workdays")


class Balance(Base):
    """Per-employee, per-leave-type, per-year allowance and remaining balance."""

    __tablename__ = "balances"

    employee_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_balances_employee_id"),
        primary_key=True,
    )
    leave_type_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("leave_types.id", name="fk_balances_leave_type_id"),
        primary_key=True,
    )
    year: Mapped[int] = mapped_column(Integer, primary_key=True)
    allowance: Mapped[int] = mapped_column(Integer, nullable=False)
    remaining: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "allowance >= 0 AND remaining BETWEEN 0 AND allowance",
            name="nonnegative",
        ),
    )
