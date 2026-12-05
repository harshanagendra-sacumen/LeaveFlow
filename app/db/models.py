"""SQLAlchemy 2.x declarative models for LeaveFlow."""

from datetime import date, datetime
from typing import Any
import uuid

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
    Uuid,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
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


class AgentConversation(Base):
    """Owner-bound AI agent conversation and sanitized working context."""

    __tablename__ = "agent_conversations"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_agent_conversations_owner_id"),
        nullable=False,
    )
    owner_role_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    workspace: Mapped[str] = mapped_column(Text, nullable=False)
    context_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "owner_role_snapshot IN ('employee', 'manager', 'hr')",
            name="owner_role_snapshot",
        ),
        CheckConstraint(
            "workspace IN ('employee', 'manager', 'hr')",
            name="workspace",
        ),
        Index("ix_agent_conversations_owner_id", "owner_id"),
    )


class AgentAction(Base):
    """Durable single-use confirmation proposal and execution receipt."""

    __tablename__ = "agent_actions"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "agent_conversations.id",
            name="fk_agent_actions_conversation_id",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    owner_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_agent_actions_owner_id"),
        nullable=False,
    )
    turn_id: Mapped[str] = mapped_column(Text, nullable=False)
    action_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_resource_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_resource_id: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    observed_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )
    preview_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'awaiting_confirmation'"),
    )
    downstream_idempotency_key: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        default=uuid.uuid4,
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    receipt_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('awaiting_confirmation', 'executing', 'succeeded', "
            "'failed', 'expired', 'dismissed', 'outcome_unknown')",
            name="status",
        ),
        Index("ix_agent_actions_conversation_id", "conversation_id"),
        Index("ix_agent_actions_owner_status", "owner_id", "status"),
    )


class AgentAuditEvent(Base):
    """Sanitized audit trail for agent authentication, proposals, and executions."""

    __tablename__ = "agent_audit_events"

    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(always=False),
        primary_key=True,
    )
    correlation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )
    action_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
    )
    actor_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("employees.id", name="fk_agent_audit_events_actor_id"),
        nullable=False,
    )
    effective_role: Mapped[str] = mapped_column(Text, nullable=False)
    workspace: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    detail_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        Index("ix_agent_audit_events_actor_created", "actor_id", desc("created_at")),
        Index("ix_agent_audit_events_action_id", "action_id"),
    )
